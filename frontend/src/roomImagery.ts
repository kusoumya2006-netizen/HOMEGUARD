/** Maps real discovered room names to bespoke architectural editorial photography. */

const ROOM_IMAGE_MAP: Readonly<Record<string, string>> = {
  "front door": "/images/room-front-door.jpg",
  "front entry": "/images/room-front-door.jpg",
  "living room": "/images/room-living.jpg",
  "piano room": "/images/room-piano.jpg",
  "office room": "/images/room-office.jpg",
};

export const HERO_SANCTUARY_IMAGE = "/images/hero-sanctuary.jpg";

export function getRoomImage(roomName: string | null | undefined): string {
  const key = (roomName ?? "").trim().toLowerCase();
  if (key in ROOM_IMAGE_MAP) {
    return ROOM_IMAGE_MAP[key];
  }
  if (key.includes("door") || key.includes("entry")) {
    return ROOM_IMAGE_MAP["front door"];
  }
  if (key.includes("piano") || key.includes("music")) {
    return ROOM_IMAGE_MAP["piano room"];
  }
  if (key.includes("office") || key.includes("study")) {
    return ROOM_IMAGE_MAP["office room"];
  }
  if (key.includes("living") || key.includes("lounge")) {
    return ROOM_IMAGE_MAP["living room"];
  }
  return HERO_SANCTUARY_IMAGE;
}
