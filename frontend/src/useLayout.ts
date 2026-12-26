import { useCallback, useEffect, useRef, useState } from 'react';
import { DataChanged, getLayout, putLayout, type Drawing, type Layout } from './api';

const HISTORY_LIMIT = 100;
const DRAFT_KEY = 'btc-graph:layout-draft-v1';
const PREVIEW_KEY = 'btc-graph:layout-preview-v1';
type LayoutDraft = { layout: Layout; inFlight?: Layout };
const writeDraft = (draft: LayoutDraft | null) => {
  try {
    if (draft) window.sessionStorage.setItem(DRAFT_KEY, JSON.stringify(draft));
    else window.sessionStorage.removeItem(DRAFT_KEY);
  } catch { /* The existing layout save remains available. */ }
};
const readDraft = (): LayoutDraft | null => {
  try {
    const draft = JSON.parse(window.sessionStorage.getItem(DRAFT_KEY) ?? 'null') as LayoutDraft | null;
    return draft?.layout && typeof draft.layout.revision === 'number' && Array.isArray(draft.layout.drawings) ? draft : null;
  } catch { return null; }
};
const readPreview = (): Layout | null => {
  try {
    const value = JSON.parse(window.sessionStorage.getItem(PREVIEW_KEY) ?? 'null') as Layout | null;
    return value && typeof value.revision === 'number' && Array.isArray(value.drawings) ? value : null;
  } catch { return null; }
};
const writePreview = (layout: Layout) => {
  try { window.sessionStorage.setItem(PREVIEW_KEY, JSON.stringify(layout)); } catch { /* Storage may be unavailable. */ }
};
const sameContents = (a: Layout, b: Layout) => a.resolution === b.resolution && a.time_zone === b.time_zone && JSON.stringify(a.drawings) === JSON.stringify(b.drawings) && JSON.stringify(a.options ?? null) === JSON.stringify(b.options ?? null);

export function useLayout() {
  const [layout, setLayout] = useState<Layout | null>(() => readDraft()?.layout ?? readPreview());
  const [message, setMessage] = useState('Carregando layout…');
  const [attempt, setAttempt] = useState(0);
  const [ready, setReady] = useState(false);
  const current = useRef<Layout | null>(null);
  const changed = useRef(0);
  const saved = useRef(0);
  const saving = useRef(false);
  const inFlight = useRef<Layout | undefined>(undefined);
  const mounted = useRef(true);
  const conflict = useRef(false);
  const flushRef = useRef<(() => Promise<void>) | null>(null);
  const drawingTimer = useRef<number | undefined>(undefined);
  const history = useRef<{ undo: Drawing[][]; redo: Drawing[][]; group: string | null }>({ undo: [], redo: [], group: null });

  useEffect(() => {
    const controller = new AbortController();
    getLayout(controller.signal).then(value => {
      if (controller.signal.aborted) return;
      const draft = readDraft();
      let restored = value;
      let status = '';
      changed.current = 0;
      saved.current = 0;
      conflict.current = false;
      if (draft && sameContents(draft.layout, value)) {
        writeDraft(null);
      } else if (draft) {
        const compatible = draft.layout.revision === value.revision || (draft.inFlight && sameContents(draft.inFlight, value));
        restored = compatible ? { ...draft.layout, revision: value.revision } : draft.layout;
        changed.current = 1;
        saved.current = 0;
        conflict.current = !compatible;
        status = compatible ? 'Alterações pendentes' : 'Layout alterado em outra sessão; alterações locais preservadas.';
        writeDraft({ layout: restored });
      }
      current.current = restored;
      writePreview(restored);
      history.current = { undo: [], redo: [], group: null };
      setLayout(restored);
      setReady(true);
      setMessage(status);
      if (draft && !conflict.current && changed.current !== saved.current) void flushRef.current?.();
    }).catch(() => { if (!controller.signal.aborted) setMessage('Não foi possível carregar o layout.'); });
    return () => controller.abort();
  }, [attempt]);

  const update = useCallback((input: Partial<Pick<Layout, 'resolution' | 'time_zone' | 'drawings' | 'options'>> | ((layout: Layout) => Partial<Pick<Layout, 'resolution' | 'time_zone' | 'drawings' | 'options'>>)) => {
    if (!current.current) return;
    const changes = typeof input === 'function' ? input(current.current) : input;
    if (!Object.keys(changes).length) return;
    current.current = { ...current.current, ...changes };
    writePreview(current.current);
    changed.current += 1;
    writeDraft({ layout: current.current, inFlight: inFlight.current });
    window.clearTimeout(drawingTimer.current);
    drawingTimer.current = window.setTimeout(() => { void flushRef.current?.(); }, changes.drawings ? 250 : 1000);
    setLayout(current.current);
    if (!conflict.current) setMessage('Alterações pendentes');
  }, []);

  const updateDrawings = useCallback((change: (drawings: Drawing[]) => Drawing[], group?: string) => {
    update(layout => {
      const drawings = change(layout.drawings);
      if (JSON.stringify(drawings) === JSON.stringify(layout.drawings)) return {};
      const stack = history.current;
      if (!group || stack.group !== group) {
        stack.undo.push(layout.drawings);
        if (stack.undo.length > HISTORY_LIMIT) stack.undo.shift();
      }
      stack.group = group ?? null;
      stack.redo = [];
      return { drawings };
    });
  }, [update]);

  const navigateDrawings = useCallback((direction: 'undo' | 'redo'): boolean => {
    let applied = false;
    update(layout => {
      const stack = history.current;
      const source = stack[direction];
      if (!source.length) return {};
      const target = stack[direction === 'undo' ? 'redo' : 'undo'];
      target.push(layout.drawings);
      if (target.length > HISTORY_LIMIT) target.shift();
      stack.group = null;
      applied = true;
      return { drawings: source.pop()! };
    });
    return applied;
  }, [update]);

  useEffect(() => {
    mounted.current = true;
    const flush = async () => {
      if (!mounted.current || !current.current || saving.current || conflict.current || changed.current === saved.current) return;
      const snapshot = current.current;
      const version = changed.current;
      saving.current = true;
      inFlight.current = snapshot;
      writeDraft({ layout: snapshot, inFlight: snapshot });
      setMessage('Salvando layout…');
      let succeeded = false;
      try {
        const result = await putLayout(snapshot);
        if (!mounted.current || !current.current) return;
        current.current = { ...current.current, revision: result.revision };
        writePreview(current.current);
        saved.current = version;
        writeDraft(changed.current === version ? null : { layout: current.current });
        succeeded = true;
        setMessage(changed.current === version ? '' : 'Alterações pendentes');
      } catch (error) {
        if (!mounted.current) return;
        conflict.current = error instanceof DataChanged;
        setMessage(error instanceof Error ? error.message : 'Não foi possível salvar o layout.');
      } finally {
        saving.current = false;
        inFlight.current = undefined;
        if (succeeded && changed.current > version) void flush();
      }
    };
    flushRef.current = flush;
    const timer = window.setInterval(() => { void flush(); }, 30000);
    const warn = (event: BeforeUnloadEvent) => {
      if (changed.current !== saved.current || saving.current) { event.preventDefault(); event.returnValue = ''; }
    };
    window.addEventListener('beforeunload', warn);
    return () => { mounted.current = false; flushRef.current = null; window.clearTimeout(drawingTimer.current); window.clearInterval(timer); window.removeEventListener('beforeunload', warn); };
  }, []);

  return { layout, ready, update, updateDrawings, navigateDrawings, message, retryLoad: () => { setMessage('Carregando layout…'); setAttempt(value => value + 1); } };
}
