/* First-party Linux image owner. Call while storage is mounted, with the
 * platform operation lock held and the visual application stopped. The
 * caller supplies the verified identity. No widget selects a path or pin. */
#pragma once
#include "vision_plan.h"
#include <QCryptographicHash>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QSaveFile>
#include <QTemporaryDir>
#include <QUuid>
#include <cerrno>
#include <fcntl.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

namespace ascent {
class VisionPlatform final {
  const QString runtime = QStringLiteral("/usrdata/ascent/runtime");
  const QString live = runtime + "/vision-v1";
  const QString spare = runtime + "/.vision-previous-" + approved::display;
  int lock = -1;
  QByteArray boot;
  static bool digest(const QByteArray &bytes, const char *hash) {
    return !bytes.isEmpty() &&
           QCryptographicHash::hash(bytes, QCryptographicHash::Sha256).toHex() == hash;
  }
  static bool directory(const QString &path) {
    struct stat st{};
    return QFileInfo(path).canonicalFilePath() == path &&
           !lstat(QFile::encodeName(path), &st) && S_ISDIR(st.st_mode) &&
           st.st_uid == geteuid() && !(st.st_mode & 0022);
  }
  static bool missing(const QString &path) {
    struct stat st{};
    return lstat(QFile::encodeName(path), &st) && errno == ENOENT;
  }
  static bool syncDir(const QString &path) {
    int fd = open(QFile::encodeName(path), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0)
      return false;
    bool ok = !fsync(fd);
    close(fd);
    return ok;
  }
  static QByteArray read(const QString &path, int limit, mode_t mode) {
    int fd = open(QFile::encodeName(path), O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0)
      return {};
    struct stat st{};
    QFile f;
    if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_uid != geteuid() ||
        (st.st_mode & 07777) != mode || st.st_nlink != 1 || st.st_size <= 0 ||
        st.st_size > limit || !f.open(fd, QIODevice::ReadOnly, QFileDevice::AutoCloseHandle)) {
      close(fd);
      return {};
    }
    auto bytes = f.read(limit + 1);
    return bytes.size() == st.st_size ? bytes : QByteArray();
  }
  static bool put(const QString &path, const QByteArray &data, mode_t mode) {
    QSaveFile file(path);
    return file.open(QIODevice::WriteOnly) && !fchmod(file.handle(), mode) &&
           file.write(data) == data.size() && file.flush() &&
           !fsync(file.handle()) && file.commit();
  }
  static bool pair(const QString &path, bool previous) {
    if (!directory(path) || (previous && !approved::previousDisplay[0]))
      return false;
    const auto files = QDir(path).entryList(QDir::AllEntries | QDir::Hidden |
                                             QDir::System | QDir::NoDotAndDotDot, QDir::Name);
    return files == QStringList{"display", "ticket", "visionctl"} &&
        digest(read(path + "/display", 32 << 20, 0700),
               previous ? approved::previousDisplay : approved::display) &&
        digest(read(path + "/visionctl", 2 << 20, 0700),
               previous ? approved::previousService : approved::service);
  }
  static QByteArray ticket(const QString &path) {
    return read(path + "/ticket", 64, 0600);
  }
  static bool arm(const QString &path, const QByteArray &value) {
    return put(path + "/ticket", value, 0600) && syncDir(path);
  }
  bool move(const QString &from, const QString &to, bool exchange) const {
    // NOREPLACE on first installation. EXCHANGE publishes both programs
    // together and makes the previous pair the rollback copy in one operation.
    return !syscall(SYS_renameat2, AT_FDCWD, QFile::encodeName(from).constData(),
                    AT_FDCWD, QFile::encodeName(to).constData(), exchange ? 2u : 1u) &&
           syncDir(runtime);
  }
  bool prior(const QString &path) const {
    return pair(path, true) && ticket(path) == "ready";
  }
 public:
  enum class Result { Blocked, Absent, Trial, Current, Previous };
  VisionPlatform() = default;
  VisionPlatform(const VisionPlatform &) = delete;
  VisionPlatform &operator=(const VisionPlatform &) = delete;
  ~VisionPlatform() { if (lock >= 0) close(lock); }

  bool acquire(const QByteArray &model, const QByteArray &hardware,
               const QByteArray &firmware, const QByteArray &bootId, bool authorized) {
    QFile id("/proc/sys/kernel/random/boot_id");
    if (lock >= 0 || !authorized || model != approved::model ||
        hardware != approved::hardware || firmware != approved::firmware ||
        bootId.size() != 36 || !id.open(QIODevice::ReadOnly) ||
        id.read(38) != bootId + '\n' || !directory(runtime))
      return false;
    int fd = open(QFile::encodeName(runtime), O_DIRECTORY | O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0)
      return false;
    if (flock(fd, LOCK_EX | LOCK_NB)) {
      close(fd);
      return false;
    }
    lock = fd;
    boot = bootId;
    return true;
  }

  bool install(const QByteArray &display, const QByteArray &service) {
    if (lock < 0 || !missing(spare) || display.size() > (32 << 20) ||
        service.size() > (2 << 20) || !digest(display, approved::display) ||
        !digest(service, approved::service))
      return false;
    const bool upgrade = approved::previousDisplay[0] != 0;
    if (upgrade ? !prior(live) : !missing(live))
      return false;
    QTemporaryDir temp(runtime + "/.vision-stage-XXXXXX");
    if (!temp.isValid())
      return false;
    const QString path = temp.path();
    if (!put(path + "/display", display, 0700) ||
        !put(path + "/visionctl", service, 0700) || !arm(path, "staged") ||
        !pair(path, false) || ticket(path) != "staged")
      return false;
    // Keep the old pair even if the final directory sync fails.
    temp.setAutoRemove(false);
    if (!upgrade)
      return move(path, live, false);
    return move(path, spare, false) && move(spare, live, true);
  }

  // Explicit retry after a failed trial, or resume after the staged
  // directory was synced but the atomic switch did not happen.
  bool retry() {
    const bool upgrade = approved::previousDisplay[0] != 0;
    return lock >= 0 && (upgrade ? prior(live) : missing(live)) &&
           pair(spare, false) && !ticket(spare).isEmpty() &&
           arm(spare, "staged") && move(spare, live, upgrade);
  }

  bool rollback() {
    if (lock < 0 || !pair(live, false))
      return false;
    if (approved::previousDisplay[0])
      return prior(spare) && move(spare, live, true);
    return missing(spare) && move(live, spare, false);
  }

  Result begin() {
    if (lock < 0)
      return Result::Blocked;
    if (missing(live))
      return Result::Absent;
    if (prior(live))
      return Result::Previous;
    if (!pair(live, false))
      return Result::Blocked;
    const auto state = ticket(live);
    if (state == "ready")
      return Result::Current;
    if (state == "staged") {
      if (approved::previousDisplay[0] && !prior(spare))
        return Result::Blocked;
      return arm(live, boot) ? Result::Trial : Result::Blocked;
    }
    const auto attempted = QUuid::fromString(QString::fromLatin1(state));
    if (state.size() != 36 || state == boot || attempted.isNull() ||
        attempted.toString(QUuid::WithoutBraces).toLatin1() != state ||
        !rollback())
      return Result::Blocked;
    return approved::previousDisplay[0] ? Result::Previous : Result::Absent;
  }
};
}  // namespace ascent
