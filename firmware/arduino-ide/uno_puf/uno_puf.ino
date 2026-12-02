// uno_puf.ino — SecureSRAM-PUF Phase 1 (Uno as stand-in DUT)
// All firmware is in puf_dump.c, which runs from .init3 BEFORE the Arduino core
// and never returns. setup()/loop() below exist only so the sketch links;
// they are never executed. Do not add code here.
// Upload with the 10 uF RESET capacitor REMOVED; fit it afterwards for captures.
void setup() {}
void loop() {}
