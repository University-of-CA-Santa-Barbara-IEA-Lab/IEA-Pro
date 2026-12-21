// Media Session reports control intent; the voice session must actually mute input.
export function registerMicrophoneControl(
  media: MediaSession | undefined,
  toggle: () => void,
): () => void {
  if (!media) return () => {};
  // TypeScript DOM types omit this optional conferencing action.
  const setHandler = media.setActionHandler.bind(media) as unknown as (action: "togglemicrophone", handler: (() => void) | null) => void;
  try {
    setHandler("togglemicrophone", toggle);
  } catch {
    return () => {};
  }
  return () => {
    try { setHandler("togglemicrophone", null); } catch { /* Unsupported browser. */ }
    reportMicrophoneActive(media, false);
  };
}

export function reportMicrophoneActive(media: MediaSession | undefined, active: boolean) {
  try { media?.setMicrophoneActive?.(active); } catch { /* Optional OS integration. */ }
}
