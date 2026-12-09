import { describe, expect, it, afterEach } from 'vitest';
import { isControllerAllowed } from '@/stores/helpers';
import { useAppStore } from '@/stores/appStore';
import { isMacOSAutoUpdateDisabled } from '@/services/silentUpdater';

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

  it('disables in-app Windows auto-updates only when backendOS is macos', () => {
    useAppStore.setState({ backendOS: 'macos' });
    expect(isMacOSAutoUpdateDisabled()).toBe(true);

    useAppStore.setState({ backendOS: 'windows' });
    expect(isMacOSAutoUpdateDisabled()).toBe(false);

    useAppStore.setState({ backendOS: 'linux' });
    expect(isMacOSAutoUpdateDisabled()).toBe(false);
  });
});
