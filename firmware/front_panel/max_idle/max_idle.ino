#include "FactoryRequest.h"
#include "BuildReceipt.h"
#include <Arduino.h>
#include "JoystickProfile.h"
#include <esp_ota_ops.h>
#include <esp_partition.h>
#include <esp_system.h>
#include "PanelDisplay.h"
#include "Timeline.h"
#include "BootGate.h"
#include "Decoder.h"
#include "Wordmark.h"
#include "PanelStatus.h"
#include "PanelMenus.h"
#include "SelectedMedia.h"
#include "PairingRadio.h"
#include "TrackerProvider.h"
#include "OptionsStore.h"

namespace {
PanelDisplay display;
constexpr int leftPin = 5;
// Appended ESP application validation SHA-256 values from the two vendor images.
constexpr uint8_t stockDigest[][32] = {
  {0x4f,0x60,0x4c,0xde,0x88,0x19,0x1f,0xff,0x68,0x4f,0xde,0xca,0xe4,0x6f,0x8a,0xce,
   0xc3,0x86,0xf2,0x12,0x0e,0x6e,0x28,0x96,0xb3,0x60,0xdb,0x2d,0xb8,0x9e,0x1c,0x2b},
  {0x13,0x79,0x03,0x90,0x2f,0x3f,0x71,0x8e,0x12,0xc1,0x8a,0xcd,0x93,0x46,0x6d,0x36,
   0xe6,0x29,0x88,0x45,0xc8,0x97,0x37,0x92,0x51,0x9d,0x8e,0x58,0xc2,0x30,0x6b,0xf3}
};
const esp_partition_t *stock = nullptr;
uint8_t stockPatch = 0;
uint32_t slotStart, redraws;
timeline::Rotation rotation;
unsigned clipId;
int decoded = -1;
bool intro = true;

uint8_t rgb[160 * 80 * 3];

void startClip(unsigned id) {
  clipId = id;
  decoded = -1;
  media::begin(id);
}

void findStock() {
  stock = nullptr;
  stockPatch = 0;
  const auto *running = esp_ota_get_running_partition();
  if (!running) return;
  auto it = esp_partition_find(ESP_PARTITION_TYPE_APP, ESP_PARTITION_SUBTYPE_ANY, nullptr);
  while (it) {
    const auto *part = esp_partition_get(it);
    uint8_t digest[32];
    if (part->address != running->address && esp_partition_get_sha256(part, digest) == ESP_OK) {
      for (unsigned i = 0; i < 2; ++i) {
        if (!memcmp(digest, stockDigest[i], sizeof(digest))) {
          stock = part;
          stockPatch = 4+i;
          esp_partition_iterator_release(it);
          return;
        }
      }
    }
    it = esp_partition_next(it);
  }
}

FactoryRequest factoryRequest;
void applyFactoryRequest(const uint8_t *data) {
  if (!factoryRequest.consume(data, 1, stockPatch, millis())) return;
  const auto *expected = stock;
  findStock();
  if (stock && stock == expected && stockPatch == data[5] &&
      esp_ota_set_boot_partition(stock) == ESP_OK) ESP.restart();
}

void sendBuildReceipt(const uint8_t *nonce) {
  const auto *running=esp_ota_get_running_partition();
  uint8_t digest[32], frame[build_receipt::frameSize];
  if(running && esp_partition_get_sha256(running,digest)==ESP_OK &&
     build_receipt::encode(frame,media::costume,stockPatch,nonce,digest))
    Serial1.write(frame,sizeof frame);
}

void sendRecoveryStatus(const uint8_t *nonce) {
  factoryRequest.observe(nonce, millis());
  // Read-only. Echo the request ID, running mode and recognized alternate app.
  uint8_t frame[16] = {0xfe, 0xef, 0x74, 0, 7, 1, 1, stockPatch};
  memcpy(frame + 8, nonce, 4);
  uint16_t sum = 0;
  for (unsigned i = 5; i < 12; ++i) sum += frame[i];
  frame[12] = sum >> 8;
  frame[13] = sum & 255;
  frame[14] = 13;
  frame[15] = 10;
  Serial1.write(frame, sizeof(frame));
}

void checkLeft() {
  if (!digitalRead(leftPin)) return;
  display.line(0, 10, "HOLD LEFT FOR STOCK");
  const uint32_t start = millis();
  while (millis() - start < 3000) {
    if (!digitalRead(leftPin)) return;
    delay(10);
  }
  if (stock && esp_ota_set_boot_partition(stock) == ESP_OK) ESP.restart();
  display.line(0, 10, "STOCK RESTORE FAILED");
  delay(1500);
}

panel::Status hud;
menus::Controls controls;
constexpr int joyPins[]={8,7,5,9,6};
unsigned heldMask=0;
menus::Key pollJoystick(uint32_t now) {
  static int sample=0,stable=0;
  static bool released=false;
  static uint32_t changed=0;
  int mask=0;
  for(int i=0;i<5;++i) if(digitalRead(joyPins[i])) mask|=1<<i;
  if(mask!=sample) { sample=mask; changed=now; }
  if(now-changed<35) return menus::None;
  heldMask=mask;
  if(!mask) released=true;
  if(mask==stable) return menus::None;
  stable=mask;
  if(!mask || !released) return menus::None;
  released=false;
  for(int i=0;i<5;++i) if(mask==(1<<i)) return static_cast<menus::Key>(i+1);
  return menus::None;
}
boot::Gate gate;
bool receiverReady(uint32_t now) {
  return gate.ready() || tracker_provider::report.current(now) || tracker_provider::displayLines.serviceReady(now);
}
panel_options::Controller options;
panel_options::Store optionStore;
void loadOptions() {
  panel_options::Values defaults={{},{4,7,8,5}};
  for(unsigned i=0;i<5;++i) defaults.keys[i]=joystick_profile::logical(i+1);
  uint8_t station[6]{}, nonce[8];
  if(esp_read_mac(station,ESP_MAC_WIFI_STA)!=ESP_OK) memset(station,0,6);
  esp_fill_random(nonce,sizeof nonce);
  options.begin(optionStore,station,nonce,defaults);
  if(options.generation()) tracker_provider::displayLines.select(options.values().rows);
}
void handleOptions(const boot::Reply &reply) {
  if(reply.length!=38) return;
  static uint8_t digest[32];
  static bool known=false;
  if(!known) {
    auto running=esp_ota_get_running_partition();
    known=running && esp_partition_get_sha256(running,digest)==ESP_OK;
  }
  auto &fields=tracker_provider::displayLines;
  uint8_t frame[55];
  const auto before=options.generation();
  if(options.handle(optionStore,reply.nonce,reply.length,known?digest:nullptr,fields.layout(),frame)) {
    if(options.generation()!=before) fields.select(options.values().rows);
    Serial1.write(frame,sizeof frame);
  }
}
boot::FrameReader uartFrames;
void pollStatus(uint32_t now) {
  static const char query[] = "MAX-IDLE-R6.13?\n";
  static size_t pos = 0;
  uartFrames.expire(now);
  hud.expire(now);
  controls.tick(now);
  for (unsigned n = 0; n < 256 && Serial1.available(); ++n) {
    const uint8_t c = Serial1.read();
    const bool binary = uartFrames.active() || c == 0xfe;
    boot::Reply reply;
    if (uartFrames.feed(c, now, reply)) {
      if(reply.opcode==0xfa) {
        tracker_provider::displayLines.measurement(now,reply.nonce,reply.length);
        continue;
      }
      if(reply.opcode==0xf9) {
        controls.action.reply(reply.nonce,reply.length,now);
        continue;
      }
      if(reply.opcode==panel_options::requestOpcode) {
        handleOptions(reply);
        continue;
      }
      if (reply.opcode == 0xf6 && reply.length == 4) {
        sendBuildReceipt(reply.nonce);
        continue;
      }
      if (reply.opcode == 0xf5 && reply.length == 10) {
        applyFactoryRequest(reply.nonce);
        continue;
      }
      if (reply.opcode == 0xf4 && reply.length == 4) {
        sendRecoveryStatus(reply.nonce);
        pos = hud.pos = 0;
        controls.interfaces.resetLine();
        controls.resetWifiLine();
        continue;
      }
      tracker_provider::receive(reply,now);
      if ((gate.ready() || tracker_provider::displayLines.serviceReady(now)) && reply.opcode==0x83) hud.reply(reply.first,reply.length,now);
      gate.receive(reply, now);
    }
    if (binary) { pos = hud.pos = 0; controls.interfaces.resetLine(); controls.resetWifiLine(); continue; }
    controls.interfaces.feed(c,now);
    controls.wifiFeed(c,now);
    hud.feed(c,now);
    pos = c == query[pos] ? pos + 1 : size_t(c == query[0]);
    if (pos == sizeof(query)-1) {
      Serial1.printf("MAX-IDLE-R6.13 gate=%s hb=%u mask=%02x clip=%u draws=%lu frame=%d stockPatch=%u mode=%s link=%c bars=%d\n",
                     receiverReady(now) ? "ready" : "wait", gate.confirmations, gate.mask,
                     clipId, (unsigned long)redraws, decoded, stockPatch, hud.mode(), hud.link, hud.bars());
      pos = 0;
    }
  }
  controls.action.send(Serial1,now);
  tracker_provider::poll(now);
  const bool coordinated=tracker_provider::displayLines.serviceReady(now);
  uint8_t op=0;
  if((coordinated || gate.ready()) && controls.requestWifi(now)) op=0x33;
  else if(coordinated && hud.request(now)) op=3;
  else if(!coordinated && !tracker_provider::report.current(now)) {
    op=gate.request(now);
    if(gate.ready() && hud.request(now)) op=3;
  }

  if (op) {
    const uint8_t request[] = {0xfe,0xef,op,0,0,0,0,13,10};
    Serial1.write(request, sizeof(request));
  }
}
}

void setup() {
  for(int pin:joyPins) pinMode(pin, INPUT_PULLDOWN);
  Serial1.setRxBufferSize(2048);
  Serial1.begin(115200, SERIAL_8N1, 44, 43);
  display.begin();
  findStock();
  checkLeft();
  loadOptions();
  startClip(0);
  slotStart = millis();
}

void loop() {
  const uint32_t now = millis();
  const menus::Key key=pollJoystick(now);
  tracker_provider::MenuSession session(controls);
  pollStatus(now);
  if(!intro && session.dispatch(now,key==menus::None?0:options.values().keys[key-1],key,heldMask,hud.mode())) {
    startClip(rotation.next(esp_random));
    slotStart = now;
  }
  const uint32_t elapsed = now-slotStart;
  if (intro && clipId == 0 && elapsed >= 90*timeline::frameMs) {
    slotStart += 90*timeline::frameMs;
    startClip(receiverReady(now) ? timeline::releaseClip : timeline::waitClip);
  }
  if (clipId == timeline::waitClip) {
    const unsigned period = timeline::waitFrames*timeline::frameMs;
    if (now-slotStart >= period) {
      slotStart += ((now-slotStart)/period)*period;
      startClip(timeline::waitClip);
    }
    if (receiverReady(now) && timeline::neutralTitle((now-slotStart)/timeline::frameMs)) {
      slotStart = now;
      startClip(timeline::releaseClip);
    }
  }
  while (now-slotStart >= media::length(clipId)*timeline::frameMs) {
    slotStart += media::length(clipId)*timeline::frameMs;
    intro = false;
    startClip(rotation.next(esp_random));
  }
  const int target = (now - slotStart) / timeline::frameMs;
  while (decoded < target) {
    ++decoded;
    const bool visible = decoded == target;
    if (media::render(clipId,decoded,visible ? rgb : nullptr) && visible) {
      if (!intro && !tracker_provider::draw(rgb,now,hud.mode(),hud.bars(),hud.link=='2'))
        wordmark::draw(rgb,hud.mode(),hud.bars());
      if(controls.page!=menus::Idle) menus::draw(rgb,controls,hud.mode());
      display.drawRGB(rgb);
      ++redraws;
    }
  }
  delay(1);
}
