import { describe, expect, it, vi } from 'vitest';
import { createResponseGate } from './responseGate';

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((settle) => { resolve = settle; });
  return { promise, resolve };
}

describe('chat response gate', () => {
  it('discards a session response after a newer selection resolves', async () => {
    const selections = createResponseGate();
    const older = deferred<string>();
    const newer = deferred<string>();
    const display = vi.fn();
    const load = async (result: Promise<string>) => {
      const isCurrent = selections.begin();
      const session = await result;
      if (isCurrent()) display(session);
    };
    const first = load(older.promise);
    const second = load(newer.promise);
    newer.resolve('session B');
    await second;
    older.resolve('session A');
    await first;
    expect(display.mock.calls).toEqual([['session B']]);
  });

  it('preserves new chat when a background refresh was already pending', async () => {
    const selections = createResponseGate();
    const refresh = deferred<string>();
    const selectionIsCurrent = selections.capture();
    let selected: string | null = 'session A';
    const response = refresh.promise.then((session) => {
      if (selectionIsCurrent()) selected = session;
    });
    selections.invalidate();
    selected = null;
    refresh.resolve('session B');
    await response;
    expect(selected).toBeNull();
  });

  it('invalidates an in-flight poll and cancel when their run ends', async () => {
    const runs = createResponseGate();
    runs.begin();
    const isCurrentRun = runs.capture();
    const poll = deferred<string>();
    const cancel = deferred<string>();
    const apply = vi.fn();
    const respond = async (result: Promise<string>) => {
      const status = await result;
      if (isCurrentRun()) apply(status);
    };
    const responses = Promise.all([respond(poll.promise), respond(cancel.promise)]);
    runs.invalidate();
    const isNextRun = runs.begin();
    poll.resolve('running');
    cancel.resolve('cancelled');
    await responses;
    expect(apply).not.toHaveBeenCalled();
    expect(isNextRun()).toBe(true);
  });
});
