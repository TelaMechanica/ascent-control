#include <cassert>
#include "PanelNetwork.h"
#include "max_idle/PanelMenus.h"
#include "max_idle/BootGate.h"

int main() {
    menus::Controls controls;
    boot::FrameReader reader;
    boot::Reply reply;
    unsigned binary=0;
    auto feed=[&](const char *line,unsigned length,uint32_t now) {
        assert(length && length < PANEL_NETWORK_LINE);
        for(unsigned i=0;i<length;++i) {
            const uint8_t c=line[i];
            const bool frame=reader.active() || c==0xfe;
            if(reader.feed(c,now,reply)) {
                assert(reply.opcode==0xf2);
                ++binary;
            }
            if(frame) {
                controls.interfaces.resetLine();
                controls.resetWifiLine();
            } else {
                controls.interfaces.feed(c,now);
                controls.wifiFeed(c,now);
            }
        }
    };
    char line[PANEL_NETWORK_LINE];
    const uint8_t name[]={'A',',','~','*'};
    controls.key(menus::Down,"NORMAL",1);
    feed(line,panel_wifi_line(line,'A',name,sizeof(name)),2);
    assert(!strcmp(controls.wifiValue(),"A,~*"));
    controls.key(menus::Right,"NORMAL",3);
    assert(!controls.requestWifi(4) && !strcmp(controls.wifiValue(),"Unavailable"));
    assert(!panel_wifi_line(line,'A',nullptr,1));
    assert(!panel_wifi_line(line,'A',name,33));
    assert(!panel_wifi_line(line,'?',name,1));
    assert(!panel_wifi_line(line,'X',nullptr,0));
    const uint8_t raw[]={0,10,0xfe};
    feed(line,panel_wifi_line(line,'C',raw,sizeof(raw)),5);
    controls.key(menus::Left,"NORMAL",6);
    assert(!strcmp(controls.wifiValue(),"000AFE"));
    feed(line,panel_wifi_line(line,'I',nullptr,0),7);
    assert(!strcmp(controls.wifiValue(),"No NetRunner profile"));
    // A new provider cannot inherit an outstanding reveal request.
    controls.key(menus::Right,"NORMAL",8);
    assert(controls.password);
    feed(line,panel_finish_line(line,snprintf(line,sizeof line,"~WA0,4142,")),9);
    assert(!controls.requestWifi(9));
    controls.key(menus::Left,"NORMAL",10);
    controls.key(menus::Right,"NORMAL",11);
    assert(controls.requestWifi(11));
    const uint8_t same[]={'A','B'};
    feed(line,panel_wifi_line(line,'A',same,sizeof same),12);
    assert(!controls.wifiPending && !controls.requestWifi(12));
    assert(!strcmp(controls.wifiValue(),"Unavailable"));
    controls.close();
    controls.openIp(menus::Up,13);
    sockaddr_in addr{};
    sockaddr_in6 addr6{};
    addr.sin_family=AF_INET;
    addr6.sin6_family=AF_INET6;
    assert(inet_pton(AF_INET,"192.0.2.1",&addr.sin_addr)==1);
    assert(inet_pton(AF_INET6,"2001:db8::1",&addr6.sin6_addr)==1);
    ifaddrs rows[4]{};
    char wlan[]="wlan0",bad[]="bad,~";
    for(unsigned i=0;i<4;++i) {
        rows[i].ifa_next=i==3?nullptr:&rows[i+1];
        rows[i].ifa_name=i==3?bad:wlan;
        rows[i].ifa_addr=i==0?(sockaddr*)&addr6:(sockaddr*)&addr;
    }
    panel_network net{};
    assert(panel_collect(&net,rows,65535) && net.count==2);
    feed(line,panel_address_line(line,&net,0),20);
    assert(!controls.addressCount());
    const uint8_t status[]={0xfe,0xef,0xf2,0,1,'~',0,'~',13,10};
    feed((const char*)status,sizeof(status),21);
    assert(binary==1);
    feed(line,panel_address_line(line,&net,1),22);
    assert(controls.addressCount()==2);
    assert(!strcmp(controls.address(0).addr,"192.0.2.1"));
    assert(!strcmp(controls.address(1).addr,"2001:db8::1"));
    assert(!panel_address_line(line,&net,2));
    assert(panel_collect(&net,nullptr,0));
    feed(line,panel_address_line(line,&net,0),23);
    assert(controls.interfaces.fresh && !controls.addressCount());
}
