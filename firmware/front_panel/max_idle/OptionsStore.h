#pragma once
#include "PanelOptions.h"
#include <nvs.h>

namespace panel_options {
struct Store {
  Read read(Record &r) {
    nvs_handle_t h;
    auto rc=nvs_open("nw-options",NVS_READONLY,&h);
    if(rc==ESP_ERR_NVS_NOT_FOUND) return Read::Missing;
    if(rc!=ESP_OK) return Read::Failed;
    size_t length=sizeof r;
    rc=nvs_get_blob(h,"profile",&r,&length);
    nvs_close(h);
    if(rc==ESP_ERR_NVS_NOT_FOUND) return Read::Missing;
    return rc==ESP_OK && length==sizeof r ? Read::Valid : Read::Failed;
  }
  bool write(const Record &r) {
    nvs_handle_t h;
    if(nvs_open("nw-options",NVS_READWRITE,&h)!=ESP_OK) return false;
    bool ok=nvs_set_blob(h,"profile",&r,sizeof r)==ESP_OK && nvs_commit(h)==ESP_OK;
    nvs_close(h);
    return ok;
  }
};
}
