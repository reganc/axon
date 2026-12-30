"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { INITIAL, reduce, type JarvisEvent, type JarvisState } from "./jarvisEvents";
import { JarvisLink, Microphone } from "./listener";
import { isSpeaking, speak, stopSpeaking, subscribeSpeaking, unlockSpeech } from "./voice";
import { keepAwake } from "./wakeLock";

const HANDS_FREE_KEY = "axon.handsfree";

interface Options {
  /** Hand each spoken request to the page instead of answering it (lessons). */
  onHeard?: (text: string) => void;
  onNavigate?: (to: { href: string; id: string; subject: string }) => void;
  onRefused?: (reason: string) => void;
}

/**
 * One conversation with Jarvis: socket, microphone, his voice, and the turn-taking
 * between them. While hands-free is on, the mic streams to our server, "Hey
 * Jarvis" opens a request at any time (also over his own voice), and after he
 * finishes speaking there is a short window to reply without the wake word.
 */
export function useJarvis(options: Options = {}) {
  const dictate = options.onHeard !== undefined;
  const [state, setState] = useState<JarvisState>(INITIAL);
  const [connected, setConnected] = useState(false);
  const [micOn, setMicOn] = useState(false);
  const [handsFree, setHandsFree] = useState(false);
  const [micError, setMicError] = useState<string | null>(null);
  const [speaking, setSpeaking] = useState(false);

  const link = useRef<JarvisLink | null>(null);
  const mic = useRef<Microphone | null>(null);
  const handsFreeRef = useRef(false);
  const wantsReply = useRef(false); // open a follow-up window once he's silent
  const cb = useRef(options);
  cb.current = options;

  useEffect(() => subscribeSpeaking(setSpeaking), []);
  useEffect(() => unlockSpeech(), []);
  const listening = handsFree && micOn;
  useEffect(() => (listening ? keepAwake() : undefined), [listening]);

  const closeMic = useCallback(() => {
    mic.current?.close();
    mic.current = null;
    setMicOn(false);
  }, []);

  const openMic = useCallback(async (): Promise<boolean> => {
    if (mic.current) return true;
    const m = new Microphone((pcm) => link.current?.sendAudio(pcm));
    mic.current = m;
    try {
      await m.open();
      setMicError(null);
      setMicOn(true);
      return mic.current === m;
    } catch (e) {
      m.close();
      if (mic.current === m) mic.current = null;
      setMicError(e instanceof Error ? e.message : "The microphone is unavailable.");
      return false;
    }
  }, []);

  const followUp = useCallback(() => {
    if (!wantsReply.current || isSpeaking()) return;
    wantsReply.current = false;
    if (handsFreeRef.current && mic.current) {
      link.current?.send({ type: "listen", follow_up: true });
    }
  }, []);
  useEffect(() => {
    if (!speaking) followUp();
  }, [speaking, followUp]);

  const onEvent = useCallback(
    (ev: JarvisEvent) => {
      setState((s) => reduce(s, ev));
      switch (ev.type) {
        case "wake":
          stopSpeaking();
          wantsReply.current = false;
          mic.current?.chime();
          break;
        case "heard":
          stopSpeaking();
          cb.current.onHeard?.(ev.data.text);
          break;
        case "say":
          void speak(ev.data.text);
          break;
        case "reminder":
          // Unconfirmed, it comes back, or goes to the phone.
          void speak(ev.data.text).then((heard) => {
            if (heard) link.current?.send({ type: "tap", action: "announced", id: ev.data.id });
          });
          break;
        case "done":
          wantsReply.current = true;
          followUp(); // he may have finished speaking already
          break;
        case "stopped":
          stopSpeaking();
          break;
        case "navigate":
          cb.current.onNavigate?.(ev.data);
          break;
      }
      // Push-to-talk: release the mic as soon as the request is over.
      const over = ev.type === "heard" || ev.type === "nothing_heard" || ev.type === "stopped";
      if (over && !handsFreeRef.current) closeMic();
    },
    [closeMic, followUp],
  );

  useEffect(() => {
    const l = new JarvisLink({
      dictate,
      onEvent,
      onConnected: (up) => {
        setConnected(up);
        if (!up) setState((s) => ({ ...s, phase: "idle", tool: null }));
      },
      onRefused: (reason) => cb.current.onRefused?.(reason),
    });
    link.current = l;
    return () => {
      l.close();
      link.current = null;
      closeMic();
      stopSpeaking();
    };
  }, [dictate, onEvent, closeMic]);

  const applyHandsFree = useCallback(
    async (on: boolean) => {
      handsFreeRef.current = on;
      setHandsFree(on);
      link.current?.setWake(on);
      if (!on) closeMic();
      else if (!(await openMic())) {
        handsFreeRef.current = false;
        setHandsFree(false);
      }
    },
    [closeMic, openMic],
  );

  // Come back up listening if that's how this device was left.
  useEffect(() => {
    if (localStorage.getItem(HANDS_FREE_KEY) === "on") void applyHandsFree(true);
  }, [applyHandsFree]);

  const toggleHandsFree = useCallback(() => {
    const on = !handsFreeRef.current;
    localStorage.setItem(HANDS_FREE_KEY, on ? "on" : "off");
    void applyHandsFree(on);
  }, [applyHandsFree]);

  const stop = useCallback(() => {
    wantsReply.current = false;
    stopSpeaking();
    link.current?.send({ type: "stop" });
  }, []);

  const talk = useCallback(async () => {
    wantsReply.current = false;
    stopSpeaking();
    if (await openMic()) {
      mic.current?.chime();
      link.current?.send({ type: "listen" });
    }
  }, [openMic]);

  const say = useCallback((text: string) => {
    const value = text.trim();
    if (!value) return;
    wantsReply.current = false;
    stopSpeaking();
    setState((s) => reduce(s, { type: "heard", data: { text: value } }));
    link.current?.send({ type: "say", text: value });
  }, []);

  const tap = useCallback((action: string, id = 0) => {
    link.current?.send({ type: "tap", action, id });
  }, []);

  const closeDocument = useCallback(() => setState((s) => ({ ...s, open: null })), []);

  return {
    state,
    connected,
    speaking,
    handsFree: listening,
    micOn,
    micError,
    toggleHandsFree,
    talk,
    stop,
    say,
    tap,
    closeDocument,
  };
}
