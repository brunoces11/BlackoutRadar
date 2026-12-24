import { useCallback, useEffect, useRef, useState } from 'react';
import { DataChanged, getLayout, putLayout, type Drawing, type Layout } from './api';

const HISTORY_LIMIT = 100;

export function useLayout() {
  const [layout, setLayout] = useState<Layout | null>(null);
  const [message, setMessage] = useState('Carregando layout…');
  const [attempt, setAttempt] = useState(0);
  const current = useRef<Layout | null>(null);
  const changed = useRef(0);
  const saved = useRef(0);
  const saving = useRef(false);
  const conflict = useRef(false);
  const drawingVersion = useRef(0);
  const flushRef = useRef<(() => Promise<void>) | null>(null);
  const drawingTimer = useRef<number | undefined>(undefined);
  const history = useRef<{ undo: Drawing[][]; redo: Drawing[][]; group: string | null }>({ undo: [], redo: [], group: null });

  useEffect(() => {
    const controller = new AbortController();
    getLayout(controller.signal).then(value => {
      if (controller.signal.aborted) return;
      current.current = value;
      history.current = { undo: [], redo: [], group: null };
      setLayout(value);
      setMessage('');
    }).catch(() => { if (!controller.signal.aborted) setMessage('Não foi possível carregar o layout.'); });
    return () => controller.abort();
  }, [attempt]);

  const update = useCallback((input: Partial<Pick<Layout, 'resolution' | 'time_zone' | 'drawings'>> | ((layout: Layout) => Partial<Pick<Layout, 'resolution' | 'time_zone' | 'drawings'>>)) => {
    if (!current.current) return;
    const changes = typeof input === 'function' ? input(current.current) : input;
    if (!Object.keys(changes).length) return;
    current.current = { ...current.current, ...changes };
    changed.current += 1;
    if (changes.drawings) {
      drawingVersion.current = changed.current;
      window.clearTimeout(drawingTimer.current);
      drawingTimer.current = window.setTimeout(() => { void flushRef.current?.(); }, 250);
    }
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
    const flush = async () => {
      if (!current.current || saving.current || conflict.current || changed.current === saved.current) return;
      const snapshot = current.current;
      const version = changed.current;
      saving.current = true;
      setMessage('Salvando layout…');
      let succeeded = false;
      try {
        const result = await putLayout(snapshot);
        if (!current.current) return;
        current.current = { ...current.current, revision: result.revision };
        saved.current = version;
        succeeded = true;
        setMessage(changed.current === version ? '' : 'Alterações pendentes');
      } catch (error) {
        conflict.current = error instanceof DataChanged;
        setMessage(error instanceof Error ? error.message : 'Não foi possível salvar o layout.');
      } finally {
        saving.current = false;
        if (succeeded && drawingVersion.current > version) void flush();
      }
    };
    flushRef.current = flush;
    const timer = window.setInterval(() => { void flush(); }, 30000);
    const warn = (event: BeforeUnloadEvent) => {
      if (changed.current !== saved.current || saving.current) { event.preventDefault(); event.returnValue = ''; }
    };
    window.addEventListener('beforeunload', warn);
    return () => { flushRef.current = null; window.clearTimeout(drawingTimer.current); window.clearInterval(timer); window.removeEventListener('beforeunload', warn); };
  }, []);

  return { layout, update, updateDrawings, navigateDrawings, message, retryLoad: () => { setMessage('Carregando layout…'); setAttempt(value => value + 1); } };
}
