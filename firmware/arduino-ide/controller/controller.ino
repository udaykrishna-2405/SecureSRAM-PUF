// controller.ino — SecureSRAM-PUF Phase 2+ (Uno as capture controller)
// All firmware is in controller_fw.c. setup() hands control to it and it never
// returns. Serial Monitor: 250000 baud, line ending "New Line".
// Old-bootloader clone? set USE_WDT to 0 at the top of controller_fw.c.
extern "C" void controller_main(void);

void setup() { controller_main(); }
void loop() {}
