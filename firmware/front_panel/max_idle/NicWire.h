#pragma once
#include <stdint.h>
static inline uint8_t nic_crc(const char *data,unsigned size) {
    uint8_t crc=0;
    for(unsigned i=0;i<size;++i) {
        crc^=(uint8_t)data[i];
        for(int bit=0;bit<8;++bit) crc=(crc<<1)^((crc&128)?7:0);
    }
    return crc;
}
