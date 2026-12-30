"use client";
// Client-side PDF.js canvas viewer (Apache-2.0, zero external network calls). Fetching the PDF via
// fetch() and drawing pages to <canvas> avoids the browser's native PDF plugin, so browsers set to
// "Download PDFs" never trigger a Save-to-folder prompt when viewing a report inline.
import { useEffect, useRef, useState } from "react";

type PdfDoc = {
  numPages: number;
  getPage(n: number): Promise<{
    getViewport(opts: { scale: number }): { width: number; height: number };
    render(opts: { canvasContext: CanvasRenderingContext2D; viewport: { width: number; height: number } }): {
      promise: Promise<void>;
      cancel(): void;
    };
  }>;
  destroy(): Promise<void>;
};

const MIN_ZOOM = 0.6;
const MAX_ZOOM = 2.2;
const ZOOM_STEP = 0.2;

export function PdfCanvasViewer({ src, title }: { src: string; title: string }) {
  const host = useRef<HTMLDivElement>(null);
  const [doc, setDoc] = useState<PdfDoc | null>(null);
  const [pages, setPages] = useState(0);
  const [zoom, setZoom] = useState(1);
  const [fitWidth, setFitWidth] = useState(760);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const el = host.current;
    if (!el) return;
    const sync = () => {
      const w = el.clientWidth - 48;
      if (w > 200) setFitWidth(Math.min(w, 960));
    };
    sync();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(sync);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  useEffect(() => {
    let live = true;
    let loaded: PdfDoc | null = null;
    const ctrl = new AbortController();
    setDoc(null);
    setPages(0);
    setError(null);

    (async () => {
      try {
        const res = await fetch(src, { credentials: "same-origin", signal: ctrl.signal });
        if (!res.ok) throw new Error(`Could not load PDF (${res.status}).`);
        const bytes = new Uint8Array(await res.arrayBuffer());
        if (!live) return;
        const pdfjs = await import("pdfjs-dist");
        pdfjs.GlobalWorkerOptions.workerSrc = new URL("pdfjs-dist/build/pdf.worker.min.mjs", import.meta.url).toString();
        const task = pdfjs.getDocument({ data: bytes });
        const pdf = (await task.promise) as unknown as PdfDoc;
        if (!live) {
          void pdf.destroy();
          return;
        }
        loaded = pdf;
        setDoc(pdf);
        setPages(pdf.numPages);
      } catch (err) {
        if (!live || ctrl.signal.aborted) return;
        setError(err instanceof Error ? err.message : "Could not display this PDF.");
      }
    })();

    return () => {
      live = false;
      ctrl.abort();
      if (loaded) void loaded.destroy();
    };
  }, [src]);

  return (
    <div className="pdf-viewer" role="region" aria-label={title}>
      <div className="pdf-toolbar">
        <span className="note">
          {pages > 0 ? `${pages} ${pages === 1 ? "page" : "pages"}` : error ? "Unable to render" : "Loading PDF…"}
        </span>
        <div className="pdf-zoom">
          <button
            type="button"
            className="btn small"
            aria-label="Zoom out"
            disabled={zoom <= MIN_ZOOM + 0.01}
            onClick={() => setZoom((z) => Math.max(MIN_ZOOM, Math.round((z - ZOOM_STEP) * 10) / 10))}
          >
            −
          </button>
          <span className="pdf-zoom-val">{Math.round(zoom * 100)}%</span>
          <button
            type="button"
            className="btn small"
            aria-label="Zoom in"
            disabled={zoom >= MAX_ZOOM - 0.01}
            onClick={() => setZoom((z) => Math.min(MAX_ZOOM, Math.round((z + ZOOM_STEP) * 10) / 10))}
          >
            +
          </button>
          <button type="button" className="btn small" disabled={zoom === 1} onClick={() => setZoom(1)}>
            Fit
          </button>
        </div>
      </div>
      <div ref={host} className="pdf-stage">
        {error ? (
          <p className="note pdf-status" role="alert">
            {error} Use Download above to save the file.
          </p>
        ) : !doc ? (
          <p className="note pdf-status" role="status">
            Loading PDF…
          </p>
        ) : (
          Array.from({ length: pages }, (_, i) => (
            <PdfPage key={i + 1} doc={doc} pageNumber={i + 1} targetWidth={fitWidth * zoom} />
          ))
        )}
      </div>
    </div>
  );
}

function PdfPage({ doc, pageNumber, targetWidth }: { doc: PdfDoc; pageNumber: number; targetWidth: number }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    let live = true;
    let renderTask: { promise: Promise<void>; cancel(): void } | null = null;

    (async () => {
      try {
        const page = await doc.getPage(pageNumber);
        if (!live) return;
        const base = page.getViewport({ scale: 1 });
        const cssScale = targetWidth / base.width;
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        const viewport = page.getViewport({ scale: cssScale * dpr });
        const canvas = canvasRef.current;
        if (!canvas) return;
        const ctx = canvas.getContext("2d");
        if (!ctx) return;
        canvas.width = Math.floor(viewport.width);
        canvas.height = Math.floor(viewport.height);
        canvas.style.width = `${Math.floor(base.width * cssScale)}px`;
        canvas.style.height = `${Math.floor(base.height * cssScale)}px`;
        renderTask = page.render({ canvasContext: ctx, viewport });
        await renderTask.promise;
      } catch {
        // Cancelled render on zoom/unmount is expected.
      }
    })();

    return () => {
      live = false;
      renderTask?.cancel();
    };
  }, [doc, pageNumber, targetWidth]);

  return <canvas ref={canvasRef} className="pdf-page" aria-label={`Page ${pageNumber}`} />;
}
