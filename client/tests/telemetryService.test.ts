import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { setTelemetryEnabled } from '../src/services/telemetryService';

const { invoke, isTauri } = vi.hoisted(() => ({
  invoke: vi.fn().mockResolvedValue(undefined),
  isTauri: vi.fn(),
}));

vi.mock('@tauri-apps/api/core', () => ({ invoke }));
vi.mock('@/utils/paths', () => ({ isTauri }));

beforeEach(() => {
  vi.useFakeTimers();
  invoke.mockClear();
  isTauri.mockReturnValue(true);
});

afterEach(() => {
  vi.useRealTimers();
});

it('sends only the final pair after the switches settle', async () => {
  setTelemetryEnabled(false, false);
  await vi.advanceTimersByTimeAsync(200);
  setTelemetryEnabled(true, false);
  await vi.advanceTimersByTimeAsync(200);
  setTelemetryEnabled(true, true);
  await vi.advanceTimersByTimeAsync(249);
  expect(invoke).not.toHaveBeenCalled();

  await vi.advanceTimersByTimeAsync(1);
  expect(invoke).toHaveBeenCalledExactlyOnceWith('telemetry_set_enabled', {
    enabled: true,
    routeTelemetryEnabled: true,
  });

  invoke.mockClear();
  setTelemetryEnabled(false, false);
  await vi.advanceTimersByTimeAsync(250);
  expect(invoke).toHaveBeenCalledExactlyOnceWith('telemetry_set_enabled', {
    enabled: false,
    routeTelemetryEnabled: false,
  });
});

it('does not schedule a desktop command in WebUI', async () => {
  isTauri.mockReturnValue(false);
  setTelemetryEnabled(true, true);
  await vi.advanceTimersByTimeAsync(250);
  expect(invoke).not.toHaveBeenCalled();
});
