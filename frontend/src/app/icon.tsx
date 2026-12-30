import { appIcon } from "@/lib/appIcon";

const SIZES = [32, 192, 512];

export function generateImageMetadata() {
  return SIZES.map((px) => ({
    id: String(px),
    size: { width: px, height: px },
    contentType: "image/png",
  }));
}

export default function Icon({ id }: { id: string }) {
  return appIcon(Number(id));
}
