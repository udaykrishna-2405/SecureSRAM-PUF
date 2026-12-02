// uno_puf.c — SecureSRAM-PUF | Phase 1: Uno R3 as stand-in DUT (pipeline validation)
// Target : Arduino Uno R3 / clone, ATmega328P @ 16 MHz, avr-gcc bare-metal
// Power cycle = USB unplug/replug (true power-on reset).
// REQUIRED: 10 uF capacitor RESET->GND while capturing (blocks DTR auto-reset).
//           Remove it to flash.
//
// The dumper runs in .init3: after SP/r1 setup (.init2), BEFORE .data/.bss init
// (.init4). It is register-only (no push / call / rcall), so no SRAM byte is
// written before it is read. Verify with `make check`.
//
// On each 'D' (0x44) received at 250000 8N1, sends 2059 bytes:
//   A5 5A C3 3C | idx | rst_bl | mcusr | 2048 B SRAM (0x0100..0x08FF) | temp L,H | sum16 L,H
//   idx    : 0 on the first read after power-up, +1 on each re-read (same SRAM)
//   rst_bl : reset flags handed over by Optiboot in r2 (recent Optiboot)
//   mcusr  : MCUSR as seen by the app (Optiboot may have cleared it)
//   sum16  : 16-bit sum of the 2048 SRAM bytes
#include <avr/io.h>

#define S_(x) #x
#define XS(x) S_(x)

// Poll-and-send one register. Inlined each time: an rcall would push into SRAM.
#define TX(reg)                     \
    "1: lds  r19, %[ucsra]   \n\t"  \
    "   sbrs r19, %[udre]    \n\t"  \
    "   rjmp 1b              \n\t"  \
    "   sts  %[udr], " reg " \n\t"

#define TXI(val) "ldi r18, " XS(val) "\n\t" TX("r18")

__attribute__((naked, used, section(".init3")))
void puf_dump(void)
{
    asm volatile(
        /* reset cause */
        "in   r3, %[mcusr]       \n\t"
        "out  %[mcusr], r1       \n\t"   // clear for next boot (r1 == 0)
        "clr  r4                 \n\t"   // read index

        /* USART0: 250000 8N1 @ 16 MHz (UBRR=3, U2X=0, 0% error) */
        "sts  %[ucsra], r1       \n\t"
        "sts  %[ubrrh], r1       \n\t"
        "ldi  r18, 3             \n\t"
        "sts  %[ubrrl], r18      \n\t"
        "ldi  r18, 0x06          \n\t"   // UCSZ01|UCSZ00: 8 data bits
        "sts  %[ucsrc], r18      \n\t"
        "ldi  r18, %[rxtx]       \n\t"
        "sts  %[ucsrb], r18      \n\t"

        /* ADC mux: internal temperature sensor (ADC8), 1.1 V reference */
        "ldi  r18, 0xC8          \n\t"
        "sts  %[admux], r18      \n\t"

        /* wait for 'D' (register-only, SRAM untouched) */
        "6: lds  r18, %[ucsra]   \n\t"
        "   sbrs r18, %[rxc]     \n\t"
        "   rjmp 6b              \n\t"
        "   lds  r18, %[udr]     \n\t"
        "   cpi  r18, 0x44       \n\t"
        "   brne 6b              \n\t"

        /* header */
        TXI(0xA5) TXI(0x5A) TXI(0xC3) TXI(0x3C)
        TX("r4") TX("r2") TX("r3")

        /* 2048 SRAM bytes from 0x0100, running 16-bit sum in r21:r20 */
        "ldi  r26, 0x00          \n\t"
        "ldi  r27, 0x01          \n\t"
        "ldi  r24, lo8(2048)     \n\t"
        "ldi  r25, hi8(2048)     \n\t"
        "clr  r20                \n\t"
        "clr  r21                \n\t"
        "2: ld   r18, X+         \n\t"
        "   add  r20, r18        \n\t"
        "   adc  r21, r1         \n\t"
        TX("r18")
        "   sbiw r24, 1          \n\t"
        "   brne 2b              \n\t"

        /* temperature: 4 conversions, keep last (prescaler 128 -> 125 kHz) */
        "ldi  r22, 4             \n\t"
        "3: ldi  r18, 0xC7       \n\t"   // ADEN|ADSC|ADPS2..0
        "   sts  %[adcsra], r18  \n\t"
        "4: lds  r18, %[adcsra]  \n\t"
        "   sbrc r18, %[adsc]    \n\t"
        "   rjmp 4b              \n\t"
        "   dec  r22             \n\t"
        "   brne 3b              \n\t"
        "lds  r22, %[adcl]       \n\t"   // ADCL must be read first
        "lds  r23, %[adch]       \n\t"
        TX("r22") TX("r23")
        TX("r20") TX("r21")

        "inc  r4                 \n\t"
        "rjmp 6b                 \n\t"   // wait for next 'D' (re-read)
        :
        : [mcusr]  "I" (_SFR_IO_ADDR(MCUSR)),
          [ucsra]  "n" (_SFR_MEM_ADDR(UCSR0A)),
          [ucsrb]  "n" (_SFR_MEM_ADDR(UCSR0B)),
          [ucsrc]  "n" (_SFR_MEM_ADDR(UCSR0C)),
          [ubrrl]  "n" (_SFR_MEM_ADDR(UBRR0L)),
          [ubrrh]  "n" (_SFR_MEM_ADDR(UBRR0H)),
          [udr]    "n" (_SFR_MEM_ADDR(UDR0)),
          [udre]   "I" (UDRE0),
          [rxc]    "I" (RXC0),
          [rxtx]   "M" ((1 << RXEN0) | (1 << TXEN0)),
          [admux]  "n" (_SFR_MEM_ADDR(ADMUX)),
          [adcsra] "n" (_SFR_MEM_ADDR(ADCSRA)),
          [adcl]   "n" (_SFR_MEM_ADDR(ADCL)),
          [adch]   "n" (_SFR_MEM_ADDR(ADCH)),
          [adsc]   "I" (ADSC)
        : "r2", "r3", "r4", "r18", "r19", "r20", "r21", "r22", "r23",
          "r24", "r25", "r26", "r27", "memory"
    );
}

#ifndef ARDUINO
int main(void) { for (;;) ; }   // unreachable; required by crt (Makefile build)
#endif
// Arduino IDE build: the sketch's setup()/loop() satisfy the core; never reached.
