// preload into a test compositor to make it read the seat named by SIMTOUCH_SEAT.
//
// wlroots gives libinput whatever seat name libseat reports, and libseat's backends do not let
// that name be chosen. without SIMTOUCH_SEAT, the real name is reported
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdlib.h>

struct libseat;

const char *
libseat_seat_name(struct libseat *seat)
{
  const char *name = getenv("SIMTOUCH_SEAT");

  if (name != NULL && name[0] != '\0')
    return name;

  const char *(*real)(struct libseat *) = (const char *(*)(struct libseat *)) dlsym(RTLD_NEXT, "libseat_seat_name");
  return real(seat);
}
