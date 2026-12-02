// controller.c — SecureSRAM-PUF | Phase 2+: capture controller
// Target : Arduino Uno R3 / clone, ATmega328P @ 16 MHz, avr-gcc bare-metal
// Role   : power-sequences up to 5 DUTs through MOSFET gate drivers, receives each
//          DUT's .init3 SRAM dump over a polled soft-UART, and streams fixed-length
//          frames to the PC. No interrupts are used; all timing is Timer1-polled.
//
// PC link: USART0 @ 250000 8N1 (exact at 16 MHz). Auto-reset on port open is
//          harmless here (gates are forced OFF in .init3). No RESET capacitor needed.
//
// Commands (ASCII, newline-terminated). Text replies always start with '#'.
//   ?                          info: firmware, pin map, limits, last reset cause
//   C <dev> <count> <off_ms>   capture <count> dumps from DUT <dev>; send X to abort
//   P <dev> <0|1>              manual power for one DUT (all others forced off)
//   O                          all DUTs off
//   G                          gate walk: each gate ON 1 s in turn (visual check)
//   L [n]                      loopback self-test, jumper D1 -> D8, NO DUT on D8
//
// Capture frame (fixed length, 2059 B):
//   A5 5A 'F' dev seqL seqH | 2052 B payload | status
//   payload = DUT SRAM 2048 B + temp L,H + sum16 L,H (zero-padded on error)
//   status  : 0 OK, 1 no sync, 2 timeout mid-frame, 3 framing error, 4 checksum bad
#ifndef F_CPU
#define F_CPU 16000000UL
#endif
#ifndef FW_VERSION
#define FW_VERSION "dev"
#endif

#include <avr/io.h>
#include <avr/interrupt.h>
#include <avr/wdt.h>
#include <util/delay.h>
#include <stdint.h>

/* ================= configuration (single place) ================= */
#define NUM_DUT          5
#define GATE_ACTIVE_HIGH 1           // 1: pin HIGH = DUT powered (NPN/N-FET -> P-FET high side)
#define GATE_SHIFT       2           // DUT n gate = PD(n+2)  = Uno D2..D6
#define GATE_MASK        ((uint8_t)(((1u << NUM_DUT) - 1u) << GATE_SHIFT))
#define RX_MASK          ((uint8_t)((1u << NUM_DUT) - 1u))   // DUT n TX -> PB(n) = Uno D8..D12
#define LED              (1u << PB5) // Uno D13
#ifndef USE_WDT
#define USE_WDT          1           // needs Optiboot (check in Phase 0)
#endif

#define PC_UBRR          3           // 16e6/(16*4)  = 250000 baud, 0.0 %
#define LOOP_UBRR        51          // 16e6/(16*52) = 19231 baud, +0.16 %
#define DUT_BAUD         19200UL
#define BIT_TICKS        ((uint16_t)(F_CPU / DUT_BAUD))      // 833 ticks per bit

#define SRAM_LEN         2048u
#define PAYLOAD          (SRAM_LEN + 4u)
#define OFF_MIN_MS       500u
#define OFF_MAX_MS       60000u
#define POWER_SETTLE_MS  5u
#define SYNC_TIMEOUT_MS  500u        // DUT boots ~65 ms after power-up
#define BYTE_TIMEOUT_MS  20u
#define LOOP_DEFAULT_N   2048u

enum { ST_OK = 0, ST_NOSYNC, ST_TIMEOUT, ST_FRAMING, ST_CHECKSUM, ST_ABORT = 0xFF };

/* ================= early init: gates OFF before anything else ================= */
uint8_t mcusr_mirror __attribute__((section(".noinit")));

static inline void gates_off(void)
{
#if GATE_ACTIVE_HIGH
    PORTD &= (uint8_t)~GATE_MASK;
#else
    PORTD |= GATE_MASK;
#endif
}

// Runs before .data/.bss init and before main: PORT level first, then DDR,
// so a gate pin never drives the ON level, not even for one cycle.
__attribute__((naked, used, section(".init3")))
void early_init(void)
{
    mcusr_mirror = MCUSR;
    MCUSR = 0;
    wdt_disable();
    gates_off();
    DDRD |= GATE_MASK;
    PORTB &= (uint8_t)~RX_MASK;      // no pull-ups: never back-power an OFF DUT
}

static inline void kick(void)
{
#if USE_WDT
    wdt_reset();
#endif
}

/* ================= PC UART ================= */
static void uart_init(uint8_t ubrr)
{
    UBRR0H = 0;
    UBRR0L = ubrr;
    UCSR0A = 0;
    UCSR0B = (1 << RXEN0) | (1 << TXEN0);
    UCSR0C = (1 << UCSZ01) | (1 << UCSZ00);
}
static void tx(uint8_t c) { while (!(UCSR0A & (1 << UDRE0))) ; UDR0 = c; }
static uint8_t rx(void)   { while (!(UCSR0A & (1 << RXC0))) kick(); return UDR0; }
static void puts_(const char *s) { while (*s) tx((uint8_t)*s++); }
static void putu(uint16_t v)
{
    char b[6]; uint8_t i = 0;
    do { b[i++] = (char)('0' + v % 10u); v /= 10u; } while (v);
    while (i) tx((uint8_t)b[--i]);
}
static void puthex(uint8_t v)
{
    static const char h[] = "0123456789ABCDEF";
    tx('0'); tx('x'); tx((uint8_t)h[v >> 4]); tx((uint8_t)h[v & 0x0F]);
}
// Wait until the last byte has fully left the shift register.
static void drain_fast(void) { while (!(UCSR0A & (1 << UDRE0))) ; _delay_us(100); }   // 250k: 40 us/byte
static void drain_slow(void) { while (!(UCSR0A & (1 << UDRE0))) ; _delay_us(1200); }  // 19.2k: 520 us/byte

static uint8_t abort_requested(void)
{
    if (UCSR0A & (1 << RXC0)) return UDR0 == 'X';
    return 0;
}

/* ================= power control ================= */
static void all_off(void)
{
    gates_off();
    PORTB &= (uint8_t)~RX_MASK;      // pull-ups OFF together with power
}
static void gate(uint8_t dev, uint8_t on)
{
    uint8_t g = (uint8_t)(1u << (dev + GATE_SHIFT));
#if GATE_ACTIVE_HIGH
    if (on) PORTD |= g; else PORTD &= (uint8_t)~g;
#else
    if (on) PORTD &= (uint8_t)~g; else PORTD |= g;
#endif
}
static void power_on(uint8_t dev)    // exactly one DUT on, pull-up only after rail is up
{
    all_off();
    gate(dev, 1);
    for (uint8_t i = 0; i < POWER_SETTLE_MS; i++) _delay_ms(1);
    PORTB |= (uint8_t)(1u << dev);
}
static void delay_ms(uint16_t ms) { while (ms--) { _delay_ms(1); kick(); } }
static uint8_t delay_ms_abortable(uint16_t ms)
{
    while (ms--) { _delay_ms(1); kick(); if (abort_requested()) return 1; }
    return 0;
}

/* ================= timeout via Timer1 overflow (4.096 ms each) ================= */
static uint16_t tmo;
static void tmo_set(uint16_t ms) { tmo = (uint16_t)(ms / 4u + 1u); TIFR1 = (1 << TOV1); }
static uint8_t expired(void)
{
    if (TIFR1 & (1 << TOV1)) {
        TIFR1 = (1 << TOV1);
        if (tmo == 0) return 1;
        tmo--;
    }
    return 0;
}
static inline void wait_until(uint16_t t) { while ((int16_t)(TCNT1 - t) < 0) ; }

/* ================= polled soft-UART RX on PINB bit (8N1, LSB first) ================= */
// returns 0..255 = byte, -1 = timeout, -2 = false start, -3 = bad stop bit
static int16_t srx(uint8_t m)
{
    while (PINB & m) if (expired()) return -1;          // wait for start edge
    uint16_t t = (uint16_t)(TCNT1 + BIT_TICKS / 2u);
    wait_until(t);
    if (PINB & m) return -2;                             // glitch, not a start bit
    uint8_t b = 0;
    for (uint8_t i = 0; i < 8; i++) {
        t += BIT_TICKS;
        wait_until(t);
        b >>= 1;
        if (PINB & m) b |= 0x80;
    }
    t += BIT_TICKS;
    wait_until(t);                                       // centre of stop bit
    if (!(PINB & m)) return -3;
    return b;
}

/* ================= one capture ================= */
static uint8_t capture(uint8_t dev, uint16_t seq, uint16_t off_ms)
{
    static const uint8_t magic[4] = { 0xA5, 0x5A, 0xC3, 0x3C };
    const uint8_t m = (uint8_t)(1u << dev);
    uint8_t status = ST_OK, k = 0;
    uint16_t sum = 0, rsum = 0;
    int16_t c;

    all_off();
    if (delay_ms_abortable(off_ms)) return ST_ABORT;    // full power-off: SRAM decays

    PORTB |= LED;
    power_on(dev);

    tmo_set(SYNC_TIMEOUT_MS);
    while (k < 4) {
        c = srx(m);
        if (c == -1) { status = ST_NOSYNC; break; }
        if (c < 0) continue;
        k = (c == magic[k]) ? (uint8_t)(k + 1) : (uint8_t)(c == magic[0]);
    }
    kick();

    tx(0xA5); tx(0x5A); tx('F'); tx(dev); tx((uint8_t)seq); tx((uint8_t)(seq >> 8));

    for (uint16_t n = 0; n < PAYLOAD; n++) {
        uint8_t b = 0;
        if (status == ST_OK) {
            tmo_set(BYTE_TIMEOUT_MS);
            c = srx(m);
            if (c == -1)     status = ST_TIMEOUT;
            else if (c < 0)  status = ST_FRAMING;
            else {
                b = (uint8_t)c;
                if (n < SRAM_LEN)            sum += b;
                else if (n == PAYLOAD - 2u)  rsum = b;
                else if (n == PAYLOAD - 1u)  rsum |= (uint16_t)b << 8;
            }
        }
        tx(b);                                           // fixed length: zero-pad on error
    }
    if (status == ST_OK && sum != rsum) status = ST_CHECKSUM;
    tx(status);

    all_off();
    PORTB &= (uint8_t)~LED;
    kick();
    return status;
}

/* ================= self-tests ================= */
static void gate_walk(void)
{
    puts_("#GATE walk start\n");
    for (uint8_t d = 0; d < NUM_DUT; d++) {
        all_off();
        gate(d, 1);
        PORTB |= LED;
        puts_("#GATE dev="); putu(d); puts_(" on\n");
        delay_ms(1000);
        all_off();
        PORTB &= (uint8_t)~LED;
        delay_ms(300);
    }
    puts_("#GATE walk done\n");
}

// Jumper D1 (TX) -> D8 (DUT0 RX). The hardware UART transmits a known pattern at
// 19200 while the soft-UART receiver on D8 reads it back. The PC sees 19200-baud
// noise during the test; ignore anything that is not a '#' line.
static void loopback(uint16_t n)
{
    uint16_t err = 0, lost = 0;
    puts_("#LOOP start n="); putu(n); puts_(" (jumper D1->D8, no DUT on D8)\n");
    drain_fast();
    all_off();
    uart_init(LOOP_UBRR);
    PORTB |= (1u << PB0);                                // safe: no DUT attached
    delay_ms(2);

    for (uint16_t i = 0; i < n; i++) {
        uint8_t b = (uint8_t)(i * 167u + 13u);           // odd multiplier: all 256 values
        while (!(UCSR0A & (1 << UDRE0))) ;
        UDR0 = b;
        tmo_set(BYTE_TIMEOUT_MS);
        int16_t c = srx(1u << PB0);
        if (c < 0) lost++;
        else if ((uint8_t)c != b) err++;
        kick();
    }

    drain_slow();
    PORTB &= (uint8_t)~(1u << PB0);
    uart_init(PC_UBRR);
    delay_ms(5);
    puts_("\n#LOOP n="); putu(n);
    puts_(" err="); putu(err);
    puts_(" lost="); putu(lost);
    puts_((err || lost) ? " FAIL\n" : " PASS\n");
}

/* ================= command parser ================= */
static char line[32];
static uint8_t readline(void)                            // returns 0 if line was too long
{
    uint8_t i = 0, ok = 1;
    for (;;) {
        char c = (char)rx();
        if (c == '\n') break;
        if (c == '\r') continue;
        if (i < sizeof(line) - 1) line[i++] = c; else ok = 0;
    }
    line[i] = 0;
    return ok;
}
// parses one unsigned number; *ok cleared if no digits or > 65535
static const char *num(const char *p, uint16_t *v, uint8_t *ok)
{
    uint32_t acc = 0; uint8_t digits = 0;
    while (*p == ' ') p++;
    while (*p >= '0' && *p <= '9') {
        acc = acc * 10u + (uint32_t)(*p++ - '0');
        if (acc > 65535u) { *ok = 0; acc = 65535u; }
        digits = 1;
    }
    if (!digits) *ok = 0;
    *v = (uint16_t)acc;
    return p;
}

static void info(void)
{
    puts_("#SecureSRAM-PUF controller fw=" FW_VERSION);
    puts_(" duts="); putu(NUM_DUT);
    puts_(" gate=D2-D6 ");
    puts_(GATE_ACTIVE_HIGH ? "active-high" : "active-low");
    puts_(" rx=D8-D12 pc=250000 dut=19200 sram="); putu(SRAM_LEN);
    puts_(" off_ms=["); putu(OFF_MIN_MS); tx(','); putu(OFF_MAX_MS); tx(']');
    puts_(" rst="); puthex(mcusr_mirror);
    tx('\n');
}

static void cmd_capture(const char *p)
{
    uint16_t dev, count, off; uint8_t ok = 1;
    p = num(p, &dev, &ok); p = num(p, &count, &ok); num(p, &off, &ok);
    if (!ok || dev >= NUM_DUT || count == 0) { puts_("#ERR usage: C <dev 0-4> <count> <off_ms>\n"); return; }
    if (off < OFF_MIN_MS) off = OFF_MIN_MS;
    if (off > OFF_MAX_MS) off = OFF_MAX_MS;

    puts_("#RUN dev="); putu(dev); puts_(" count="); putu(count);
    puts_(" off_ms="); putu(off); tx('\n');

    uint16_t good = 0, bad = 0;
    for (uint16_t s = 0; s < count; s++) {
        uint8_t st = capture((uint8_t)dev, s, off);
        if (st == ST_ABORT) {
            puts_("#ABORT seq="); putu(s); tx('\n');
            break;
        }
        if (st == ST_OK) good++; else bad++;
        if (abort_requested()) { puts_("#ABORT seq="); putu((uint16_t)(s + 1u)); tx('\n'); break; }
    }
    puts_("#DONE ok="); putu(good); puts_(" fail="); putu(bad); tx('\n');
}

static void cmd_power(const char *p)
{
    uint16_t dev, on; uint8_t ok = 1;
    p = num(p, &dev, &ok); num(p, &on, &ok);
    if (!ok || dev >= NUM_DUT || on > 1) { puts_("#ERR usage: P <dev 0-4> <0|1>\n"); return; }
    if (on) power_on((uint8_t)dev); else all_off();
    puts_("#OK P "); putu(dev); tx(' '); putu(on); tx('\n');
}

static void cmd_loop(const char *p)
{
    uint16_t n; uint8_t ok = 1;
    num(p, &n, &ok);
    if (!ok || n == 0) n = LOOP_DEFAULT_N;
    loopback(n);
}

#ifdef ARDUINO
// Arduino IDE build: called from setup(). The core's init() has already run
// (Timer0 IRQ, Timer1 PWM mode, sei); all of that is undone below.
void controller_main(void)
#else
int main(void)
#endif
{
    cli();                                               // no interrupts: soft-UART timing
    TIMSK0 = 0; TIMSK1 = 0; TIMSK2 = 0;
    DDRB = LED;                                          // PB0..PB4 inputs, no pull-ups
    PORTB = 0;
    all_off();
    TCCR1A = 0;
    TCCR1B = (1 << CS10);                                // Timer1 free-running @ 16 MHz
    uart_init(PC_UBRR);
#if USE_WDT
    wdt_enable(WDTO_2S);
#endif

    puts_("#READY "); info();

    for (;;) {
        if (!readline()) { puts_("#ERR line too long\n"); continue; }
        const char *p = line + 1;
        switch (line[0]) {
        case '?': info();            break;
        case 'C': cmd_capture(p);    break;
        case 'P': cmd_power(p);      break;
        case 'O': all_off(); puts_("#OK all off\n"); break;
        case 'G': gate_walk();       break;
        case 'L': cmd_loop(p);       break;
        case 0:                      break;              // empty line
        default:  puts_("#ERR unknown command (? C P O G L)\n");
        }
        kick();
    }
}
