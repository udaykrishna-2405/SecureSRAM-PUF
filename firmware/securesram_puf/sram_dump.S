; ------------------------------------------------------------------
; SecureSRAM-PUF : SRAM power-up dumper for ATmega328P (Arduino Uno)
;
; Runs in .init3 -> after the stack pointer is set (.init2),
; before __do_copy_data / __do_clear_bss (.init4).
; Uses ONLY registers: no stack, no CALL, no SRAM writes,
; so the power-up SRAM state is preserved for as many reads as needed.
; ------------------------------------------------------------------
#include <avr/io.h>

; Transmit one register over UART (polls UDRE0, register-only)
.macro TX reg
1:  lds  r16, UCSR0A
    sbrs r16, UDRE0
    rjmp 1b
    sts  UDR0, \reg
.endm

; Transmit one constant character
.macro TXC ch
    ldi  r19, \ch
    TX   r19
.endm

    .section .init3,"ax",@progbits
    .global puf_dump
puf_dump:
    cli                                 ; no interrupts, ever

    ; ---- UART0: 115200 baud @ 16 MHz, double speed (U2X0), 8N1 ----
    ldi  r16, (1<<U2X0)
    sts  UCSR0A, r16
    clr  r16
    sts  UBRR0H, r16
    ldi  r16, 16                        ; UBRR = 16 -> 117647 baud (2.1% err, OK)
    sts  UBRR0L, r16
    ldi  r16, (1<<RXEN0)|(1<<TXEN0)
    sts  UCSR0B, r16
    ldi  r16, (1<<UCSZ01)|(1<<UCSZ00)
    sts  UCSR0C, r16

; ---- wait for 'D' command from host ----
wait_cmd:
    lds  r16, UCSR0A
    sbrs r16, RXC0
    rjmp wait_cmd
    lds  r17, UDR0
    cpi  r17, 'D'
    brne wait_cmd

; ---- header ----
    TXC 'S'
    TXC 'R'
    TXC 'A'
    TXC 'M'

; ---- dump SRAM 0x0100 .. 0x08FF (2048 bytes) ----
    ldi  r26, lo8(RAMSTART)             ; X pointer = 0x0100
    ldi  r27, hi8(RAMSTART)
    ldi  r24, lo8(RAMEND+1)             ; end = 0x0900
    ldi  r25, hi8(RAMEND+1)
send_loop:
    ld   r18, X+                        ; read-only access
    TX   r18
    cp   r26, r24
    cpc  r27, r25
    brne send_loop

; ---- footer ----
    TXC 'E'
    TXC 'N'
    TXC 'D'
    TXC '!'

    rjmp wait_cmd                       ; loop forever, never reach C init