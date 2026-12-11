import { describe, expect, it, afterEach } from 'vitest';
import { isControllerAllowed } from '@/stores/helpers';
import { useAppStore } from '@/stores/appStore';
import { isMacOSAutoUpdateDisabled, tryAutoInstallUpdate } from '@/services/silentUpdater';
import { resolvePreferredController } from '@/utils/controller';
import type { ControllerItem } from '@/types/interface';

describe('macOS controller & auto-update compatibility', () => {
  afterEach(() => {
    useAppStore.setState({ backendOS: '' });
  });

  it('allows petit_macos to run tasks and options restricted to petit_windows', () => {
    expect(isControllerAllowed({ controller: ['petit_windows'] }, 'petit_macos', 'deny')).toBe(true);
    expect(isControllerAllowed({ controller: ['petit_macos'] }, 'petit_macos', 'deny')).toBe(true);
    expect(isControllerAllowed({ controller: ['petit_windows'] }, 'petit_windows', 'deny')).toBe(true);
    expect(isControllerAllowed({ controller: ['adb_only'] }, 'petit_macos', 'deny')).toBe(false);
    expect(isControllerAllowed({}, 'petit_macos', 'deny')).toBe(true);
  });

  it('resolves MacOS controller as fallback when no Win32 controller is present', () => {
    const controllers: ControllerItem[] = [
      { name: 'petit_macos', type: 'MacOS' },
    ];
    expect(resolvePreferredController(controllers)?.name).toBe('petit_macos');
  });

  it('disables in-app Windows auto-updates only when backendOS is macos', async () => {
    useAppStore.setState({ backendOS: 'macos' });
    expect(isMacOSAutoUpdateDisabled()).toBe(true);
    expect(await tryAutoInstallUpdate()).toBe(false);

    useAppStore.setState({ backendOS: 'windows' });
    expect(isMacOSAutoUpdateDisabled()).toBe(false);

    useAppStore.setState({ backendOS: 'linux' });
    expect(isMacOSAutoUpdateDisabled()).toBe(false);
  });
});
