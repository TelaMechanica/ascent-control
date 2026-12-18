#pragma once
#define PANEL_EXTERNAL_ART
#include "TrackerRadio.h"
#include "TrackerReport.h"
#include "PanelFields.h"
#include "DisplayLines.h"
#include "BootGate.h"
#include "PanelMenus.h"
#include "Wordmark.h"

namespace tracker_provider {
static PanelReport report;
static PanelFields fields;
static DisplayLines displayLines;
static bool started=false;
static StationMslMenu editor;
using Page = StationMslMenu::Page;
static menus::FieldKeys field;
static bool browsing=false;
static uint32_t lastScroll=0;
inline bool editing() { return editor.page!=Page::Closed; }

static_assert(sizeof(boot::Reply::nonce)>=sizeof(matc::Track),"UART payload too small");

// Expire session state before accepting any reply, even if the next frame is
// already a new status report. Keep locally saved selectors across sessions.
inline bool current(uint32_t now) {
  static bool connected=false;
  const bool active=report.current(now);
  if(connected!=active) displayLines.trackerChanged();
  if(active) { connected=true; return true; }
  if(connected) {
    connected=false;
    fields=PanelFields{};
    tracker_radio::sources=matc::SourceList{};
    tracker_radio::peerAckAt.store(0);
    if(editor.page==Page::Edit || editor.page==Page::Loading || editor.page==Page::Saving) {
      editor.writeUnverified=editor.page==Page::Saving;
      editor.page=Page::Failed;
    }
  }
  return false;
}

inline void receive(const boot::Reply &reply,uint32_t now) {
  current(now);
  using namespace tracker_radio;
#ifdef MATC_RUNTIME_PAIRING
  if(reply.opcode==panel_pairing::requestOpcode) {
    panel_pairing::controller.request(reply.nonce,reply.length,now,started && report.current(now));
    return;
  }
#endif
  if(reply.opcode==matc::stationReplyOpcode && reply.length==matc::stationPayloadSize) {
    if(displayLines.reply(now,reply.nonce,reply.length)) return;
    report.reply(now,reply.nonce,reply.length);
    if(!current(now)) return;
    fields.reply(now,reply.nonce,reply.length);
    editor.reply(now,reply.nonce,reply.length);
  } else if(reply.opcode==matc::statusOpcode && !reply.length) {
    sendStatus();
  } else if(reply.opcode==matc::pairingQueryOpcode && !reply.length) {
    sendPairingStatus();
  } else if(reply.opcode==matc::trackerOpcode && started && report.current(now)) {
    matc::dispatchTrack(matc::trackerOpcode,reply.opcode,reply.nonce,reply.length,receiveTrack);
  }
}
inline void poll(uint32_t now) {
  using namespace tracker_radio;
  displayLines.poll(now,stationRequestId,sendStationRequest);
  report.poll(now,stationRequestId,sendStationRequest);
  sources.expire(now);
#ifdef MATC_RUNTIME_PAIRING
  if(started)panel_pairing::poll(report.current(now));
#endif
  if(!current(now)) return;
  if(!started) {
#ifdef MATC_RUNTIME_PAIRING
    panel_pairing::begin();
#endif
    beginRadio();
    started=true;
    bootPhase=3;
    sendStatus();
  }
  if(!displayLines.selected()) fields.poll(now,stationRequestId,sendStationRequest);
  sendPresence(now);
}
// Only home presses are remapped. The editor always uses physical keys.
inline bool input(uint32_t now, unsigned action, menus::Key key, unsigned held) {
  using namespace tracker_radio;
  const bool available=started && current(now);
  if(browsing && (!available || now-lastScroll>=8000)) {
    browsing=false;
    return true; // Consume the closing edge so it cannot trigger a home action.
  }
  if(browsing) {
    if(key==field.back() || key==menus::Center) browsing=false;
    else if(key==field.previous() || key==field.next()) {
      sources.scroll(key==field.previous()?-1:1);
      lastScroll=now;
    }
    return true;
  }
  if(editing()) {
    if(key==field.back() && editor.page!=Page::Saving) {
      editor=StationMslMenu{};
      return true;
    }
    if(!available && editor.page==Page::Failed) return true;
    // Numeric fields increase toward Up or Right, including held repeats.
    const auto increase=field.entry<=menus::Down?menus::Right:menus::Up;
    const auto decrease=field.entry<=menus::Down?menus::Left:menus::Down;
    const unsigned edge=key==increase?1:key==decrease?2:key==menus::Center?16:0;
    held=held==(1u<<(increase-1))?1:held==(1u<<(decrease-1))?2:0;
    editor.update(now,available?edge:0,available?held:0,stationRequestId,sendStationRequest);
    return true;
  }
  if(action<6) return false;
  if(!available) return true;
  field.open(key);
  switch(action) {
    case 6:
      browsing=true;
      lastScroll=now;
      break;
    case 10:
      editor.update(now,StationMslMenu::center,0,stationRequestId,sendStationRequest);
      break;
  }
  return true;
}

// Snapshot before polling because a timeout or receiver reply can close a menu.
// A closing press must never dispatch its reassigned home action on the same tick.
struct MenuSession {
  menus::Controls &controls;
  const bool local, tracker;
  explicit MenuSession(menus::Controls &c)
    : controls(c), local(c.page!=menus::Idle), tracker(editing() || browsing) {}

  bool dispatch(uint32_t now, unsigned action, menus::Key key, unsigned held,
                const char *mode) {
    if(local) {
      if(controls.page!=menus::Idle) controls.key(key,mode,now);
      return controls.page==menus::Idle;
    }
    if(tracker && !editing() && !browsing) return true;
    if((action==12 || action==13) && !tracker) controls.openWidget(key,action,now);
    else if(action==11 && !tracker) controls.openIp(key,now);
    else if(!input(now,action,key,held))
      controls.key(static_cast<menus::Key>(action),mode,now,key);
    return tracker && !editing() && !browsing;
  }
};

inline void drawEditor(uint8_t *rgb) {
  memset(rgb,0,160*80*3);
  menus::text(rgb,4,2,"Station elevation",0xe2a87e);
  const char *status="", *hint="";
  switch(editor.page) {
    case Page::Loading: status="Reading receiver..."; break;
    case Page::Edit:
      status=editor.metres!=editor.previous?"Unsaved edit":editor.wasSet?"Receiver value":"No saved value";
      hint=field.entry<=menus::Down?"Left -  Right +  IN save":"Up +  Down -  IN save";
      break;
    case Page::Saving: status="Saving to receiver..."; break;
    case Page::Saved: status="Saved on receiver"; break;
    case Page::Failed:
      status=editor.changed?"Receiver value changed":editor.writeUnverified?"Save unconfirmed":"Receiver unavailable";
      hint="IN to retry";
      break;
    case Page::Closed: return;
  }
  if(editor.page==Page::Edit || editor.page==Page::Saving || editor.page==Page::Saved) {
    char value[26];
    snprintf(value,sizeof(value),"%.10g m MSL",editor.metres);
    menus::text(rgb,4,17,value,0xffffff);
  }
  menus::text(rgb,4,32,status,0xece3db);
  menus::text(rgb,4,48,hint,0xece3db);
  if(editor.page==Page::Edit || editor.page==Page::Failed)
    menus::text(rgb,4,63,field.hint(),0xece3db);
}

inline bool draw(uint8_t *rgb,uint32_t now,const char *mode,int quality=-1,bool radioLinked=false) {
  using namespace tracker_radio;
  if(editing()) { drawEditor(rgb); return true; }
  const bool tracker=report.current(now);
  if(!tracker) browsing=false;
  if(browsing && now-lastScroll<8000) {
    memset(rgb,0,160*80*3);
    menus::text(rgb,4,2,sources.count()?"Tracker sources":"Waiting for sources",0xe2a87e);
    for(unsigned i=0;i<4;++i) {
      const char *label=sources.label(i);
      if(label && *label) menus::text(rgb,4,16+12*i,label,i?0xaaa29d:0xffffff,24);
    }
    menus::text(rgb,4,67,field.hint(),0xa99e97);
    return true;
  }
  browsing=false;
  // Signal uses the stock display level, never the numeric modulation index.
  const int reported=report.bars(now);
  const int bars=quality>=0?quality:reported;
  const uint32_t ack=peerAckAt.load();
  if(displayLines.selected() || !tracker || !fields.current(now)) {
    DisplayLines::Labels labels{};
    displayLines.format(labels,now,mode,tracker,ready,ack && now-ack<3500,
                        sources.freshCount(now),sources.streaming());
    const char *lines[4]={labels[0],labels[1],labels[2],labels[3]};
    for(int row=0;row<4;++row) if(displayLines.layout()[row]==5) {
      lines[row]="";
      wordmark::signalBars(rgb,157,6+8*row,bars);
    }
    menus::idleLines(rgb,lines,radioLinked);
    return true;
  }
  const auto view=fields.scene(0,ready,ack && now-ack<3500,sources.freshCount(now),sources.streaming());
  // A three-selector bridge retains the receiver mode above its saved fields.
  const char *lines[4]={mode,view.labels[0],view.labels[1],view.labels[2]};
  wordmark::signalBars(rgb,157,38,bars);
  menus::idleLines(rgb,lines,radioLinked);
  return true;
}
}
