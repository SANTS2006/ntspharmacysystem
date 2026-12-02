/** Reads a barcode with the device camera. The decoder is downloaded only when the scanner is first opened. */
import { Check } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Modal, Spinner } from "./ui";

function cameraProblem(e: unknown): string {
  const name = (e as { name?: string })?.name;
  if (name === "NotAllowedError" || name === "SecurityError") return "Camera access was blocked. Allow the camera for this site in your browser, then open the scanner again.";
  if (name === "NotFoundError" || name === "OverconstrainedError") return "No camera was found on this device.";
  if (name === "NotReadableError") return "The camera is being used by another application. Close it and try again.";
  return "The camera could not be started.";
}

export function BarcodeScanner({ onScan, onClose }: { onScan: (code: string) => void; onClose: () => void }) {
  const video = useRef<HTMLVideoElement>(null);
  const [state, setState] = useState<"starting" | "scanning" | "failed">("starting");
  const [problem, setProblem] = useState("");
  const [typed, setTyped] = useState("");
  const found = useRef(onScan); found.current = onScan;
  const done = useRef(false);
  const finish = (code: string) => { const clean = code.trim(); if (!clean || done.current) return; done.current = true; found.current(clean); };

  useEffect(() => {
    let stopped = false;
    let stop: (() => void) | undefined;
    done.current = false;
    (async () => {
      try {
        if (!navigator.mediaDevices?.getUserMedia) throw new Error("unsupported");
        const { BrowserMultiFormatReader } = await import("@zxing/browser");
        if (stopped || !video.current) return;
        const controls = await new BrowserMultiFormatReader().decodeFromConstraints({ video: { facingMode: "environment" } }, video.current, (result) => { if (result) finish(result.getText()); });
        if (stopped) { controls.stop(); return; }
        stop = () => controls.stop();
        setState("scanning");
      } catch (e) {
        if (!stopped) { setProblem(cameraProblem(e)); setState("failed"); }
      }
    })();
    return () => { stopped = true; stop?.(); };
  }, []);

  return (
    <Modal title="Scan a barcode" onClose={onClose}>
      <div className="space-y-4">
        {state === "failed" ? <p role="alert" className="alert alert-error">{problem}</p> : (
          <div className="relative overflow-hidden rounded-xl bg-[#000]">
            <video ref={video} muted playsInline aria-label="Camera view" className="aspect-[4/3] w-full object-cover" />
            <span aria-hidden className="pointer-events-none absolute inset-x-8 top-1/2 h-0.5 -translate-y-1/2 animate-pulse bg-red-500" />
          </div>)}
        <p role="status" className="flex items-center justify-center gap-2 text-sm text-muted">{state === "starting" ? <><Spinner />Starting the camera…</> : state === "scanning" ? "Hold the barcode steady in front of the camera." : "You can still type the code below."}</p>
        <div className="flex gap-2">
          <input aria-label="Barcode number" className="min-w-0 flex-1" value={typed} maxLength={32} placeholder="Enter your barcode number" onChange={(e) => setTyped(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); finish(typed); } }} />
          <button type="button" className="btn btn-outline" disabled={!typed.trim()} onClick={() => finish(typed)}><Check size={15} aria-hidden />Use code</button>
        </div>
      </div>
    </Modal>
  );
}
