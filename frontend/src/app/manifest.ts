import type { MetadataRoute } from "next";
import { INK } from "@/lib/appIcon";

/** Lets a phone or tablet keep Jarvis on its home screen and open it full screen. */
export default function manifest(): MetadataRoute.Manifest {
  return {
    name: "Jarvis",
    short_name: "Jarvis",
    description: "The household's voice assistant",
    start_url: "/",
    display: "standalone",
    background_color: INK,
    theme_color: INK,
    icons: [
      { src: "/icon/192", sizes: "192x192", type: "image/png" },
      { src: "/icon/512", sizes: "512x512", type: "image/png" },
    ],
  };
}
