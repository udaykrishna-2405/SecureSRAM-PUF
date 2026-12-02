// dut_dumper.c — SecureSRAM-PUF | DUT firmware for the 5 bare ATmega328P-PU chips
// NOT for the Uno. Flashed once per chip via Uno-as-ISP (Phase 4).
// Clock : 8 MHz internal RC. Fuses: lfuse=0xE2 hfuse=0xD9 efuse=0xFF
// Runs in .init3, register-only (no push / call / rcall): SRAM is read untouched.
//
// Output (8N1, 19200 baud on PD1/TXD, DIP pin 3), sent once per power-up:
//   A5 5A C3 3C | 2048 B SRAM (0x0100..0x08FF) | temp ADC L,H | sum16 L,H
#include <avr/io.h>

#define UBRR_VAL 25            // 8e6/(16*19200)-1 = 25.04 -> 19231 baud (+0.16 %)

#define S_(x) #x
#define XS(x) S_(x)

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
        /* USART0: 19200 8N1, TX only */
        "sts  %[ubrrh], r1       \n\t"
        "ldi  r18, %[ubrr]       \n\t"
        "sts  %[ubrrl], r18      \n\t"
        "ldi  r18, 0x06          \n\t"
        "sts  %[ucsrc], r18      \n\t"
        "ldi  r18, %[txen]       \n\t"
        "sts  %[ucsrb], r18      \n\t"

        /* sync magic */
        TXI(0xA5) TXI(0x5A) TXI(0xC3) TXI(0x3C)

        /* 2048 bytes from 0x0100, 16-bit sum in r21:r20 */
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

        /* on-die temperature (ADC8, 1.1 V ref), keep 4th conversion, prescaler 64 */
        "ldi  r18, 0xC8          \n\t"
        "sts  %[admux], r18      \n\t"
        "ldi  r22, 4             \n\t"
        "3: ldi  r18, 0xC6       \n\t"
        "   sts  %[adcsra], r18  \n\t"
        "4: lds  r18, %[adcsra]  \n\t"
        "   sbrc r18, %[adsc]    \n\t"
        "   rjmp 4b              \n\t"
        "   dec  r22             \n\t"
        "   brne 3b              \n\t"
        "lds  r22, %[adcl]       \n\t"
        "lds  r23, %[adch]       \n\t"
        TX("r22") TX("r23")
        TX("r20") TX("r21")

        "5: rjmp 5b              \n\t"
        :
        : [ucsra]  "n" (_SFR_MEM_ADDR(UCSR0A)),
          [ucsrb]  "n" (_SFR_MEM_ADDR(UCSR0B)),
          [ucsrc]  "n" (_SFR_MEM_ADDR(UCSR0C)),
          [ubrrl]  "n" (_SFR_MEM_ADDR(UBRR0L)),
          [ubrrh]  "n" (_SFR_MEM_ADDR(UBRR0H)),
          [udr]    "n" (_SFR_MEM_ADDR(UDR0)),
          [udre]   "I" (UDRE0),
          [ubrr]   "M" (UBRR_VAL),
          [txen]   "M" (1 << TXEN0),
          [admux]  "n" (_SFR_MEM_ADDR(ADMUX)),
          [adcsra] "n" (_SFR_MEM_ADDR(ADCSRA)),
          [adcl]   "n" (_SFR_MEM_ADDR(ADCL)),
          [adch]   "n" (_SFR_MEM_ADDR(ADCH)),
          [adsc]   "I" (ADSC)
        : "r18", "r19", "r20", "r21", "r22", "r23", "r24", "r25", "r26", "r27", "memory"
    );
}

int main(void) { for (;;) ; }   // unreachable; required by crt
