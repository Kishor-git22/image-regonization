import type { ScanResult } from '../api';
import { logScanTimes, startScanTimer } from '../scanTiming';

const match = { status: 'match', artwork: { id: 'met:1' } } as ScanResult;

function clock(...times: number[]) {
  return jest.fn(() => times.shift() ?? 0);
}

it('splits a scan into prepare, request and shown times', () => {
  const log = jest.spyOn(console, 'log').mockImplementation(() => {});
  const timer = startScanTimer(clock(1000, 1040, 1290, 1310));
  timer.prepared();
  timer.answered();
  expect(timer.shown(match)).toEqual({ prepareMs: 40, requestMs: 250, shownMs: 20, totalMs: 310 });
  expect(log).toHaveBeenCalledWith('scan timing result=match artwork=met:1 prepare=40ms request=250ms shown=20ms total=310ms');
  log.mockRestore();
});

it('leaves out the artwork when there is no match', () => {
  const log = jest.fn();
  logScanTimes({ status: 'no_match' }, { prepareMs: 1, requestMs: 2, shownMs: 3, totalMs: 6 }, true, log);
  expect(log).toHaveBeenCalledWith('scan timing result=no_match prepare=1ms request=2ms shown=3ms total=6ms');
});

it('logs nothing in a release build', () => {
  const log = jest.fn();
  logScanTimes(match, { prepareMs: 1, requestMs: 2, shownMs: 3, totalMs: 6 }, false, log);
  expect(log).not.toHaveBeenCalled();
});
