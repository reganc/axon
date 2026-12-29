// Hands a lesson Jarvis just opened over to the lesson page, which starts it.
const key = (checkoutId: string) => `axon.autostart.${checkoutId}`;

export function queueLesson(checkoutId: string, subject: string): void {
  sessionStorage.setItem(`axon.spine.title.${checkoutId}`, subject);
  sessionStorage.setItem(key(checkoutId), subject);
}

/** The subject to start with, once; null when the lesson wasn't opened by voice. */
export function takeLesson(checkoutId: string): string | null {
  const subject = sessionStorage.getItem(key(checkoutId));
  sessionStorage.removeItem(key(checkoutId));
  return subject;
}
