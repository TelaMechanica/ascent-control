// Synthetic boot owner in a private directory. Never launch the display here.
#include "vision_platform.h"
#include <cstdio>

static QByteArray readInput(const char *name) {
  QFile f(name);
  return f.open(QIODevice::ReadOnly) ? f.readAll() : QByteArray();
}
int main(int argc, char **argv) {
  using Owner = ascent::VisionPlatform;
  using Result = Owner::Result;
  if (argc != 2)
    return 1;
  QByteArray action(argv[1]);
  auto boot = readInput("/proc/sys/kernel/random/boot_id").trimmed();
  Owner owner;
  Owner rejected;
  QByteArray other = boot;
  other[0] = other[0] == '0' ? '1' : '0';
  using namespace ascent::approved;
  if (rejected.acquire(model, hardware, firmware, boot, false) ||
      rejected.acquire(model, hardware, firmware, other, true) ||
      rejected.acquire(model, hardware, "unsupported", boot, true) ||
      rejected.acquire(model, "other", firmware, boot, true) ||
      rejected.acquire("other", hardware, firmware, boot, true) ||
      rejected.begin() != Result::Blocked || rejected.retry() || rejected.rollback())
    return 8;
  if (!owner.acquire(ascent::approved::model, ascent::approved::hardware,
                     ascent::approved::firmware, boot, true))
    return 2;
  if (rejected.acquire(model, hardware, firmware, boot, true))
    return 9;
  if (action == "install")
    return owner.install(readInput("display"), readInput("visionctl")) ? 0 : 3;
  if (action == "retry")
    return owner.retry() ? 0 : 7;
  if (action == "rollback")
    return owner.rollback() ? 0 : 4;
  if (action != "begin")
    return 5;
  switch (owner.begin()) {
    case Result::Current: puts("current"); break;
    case Result::Previous: puts("previous"); break;
    case Result::Trial: puts("trial"); break;
    case Result::Absent: puts("absent"); break;
    default: return 6;
  }
}
