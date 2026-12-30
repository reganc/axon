import { ImageResponse } from "next/og";

// The phone draws these outside the page, where CSS variables don't reach.
// Values of --bg and --accent, dark theme (app/globals.css).
export const INK = "#0d0d11";
const ACCENT = "#818cf8";

/** The orb, as the app's icon. */
export function appIcon(px: number): ImageResponse {
  const ring = Math.round(px * 0.56);
  return new ImageResponse(
    (
      <div
        style={{
          width: "100%",
          height: "100%",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          background: INK,
        }}
      >
        <div
          style={{
            width: ring,
            height: ring,
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            borderRadius: "50%",
            border: `${Math.round(px * 0.045)}px solid ${ACCENT}`,
          }}
        >
          <div
            style={{ width: ring * 0.5, height: ring * 0.5, borderRadius: "50%", background: ACCENT }}
          />
        </div>
      </div>
    ),
    { width: px, height: px },
  );
}
