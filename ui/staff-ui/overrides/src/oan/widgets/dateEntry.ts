import { setTouched } from '@openg2p/registry-widgets';
import { widgetConfig } from '../intake/widgetConfigs';

type DateStore = {
    dispatch: (action: unknown) => unknown;
    getState: () => { widget: { values?: Record<string, unknown>; errors?: Record<string, string[]> } };
};

type DateInput = HTMLInputElement & { value: string };

const wrappedStores = new WeakSet<object>();
let listenersInstalled = false;
const unfinishedYears = new WeakMap<DateInput, string>();

function sameMessages(a: unknown, b: unknown): boolean {
    return Array.isArray(a) && Array.isArray(b) && a.length === b.length &&
        a.every((message, index) => message === b[index]);
}

/** Install before widgets mount: Redux setError is the only filtered action. */
export function installDateEntry(store: DateStore): void {
    if (!wrappedStores.has(store)) {
        const original = store.dispatch.bind(store);
        store.dispatch = (action: unknown) => {
            const value = action as { type?: unknown; payload?: { widgetId?: unknown; errors?: unknown } };
            const id = value?.payload?.widgetId;
            if (value?.type === 'widget/setError' && typeof id === 'string') {
                const current = store.getState().widget.errors?.[id];
                if (sameMessages(current, value.payload?.errors)) return action;
            }
            return original(action);
        };
        wrappedStores.add(store);
    }
    if (listenersInstalled || typeof document === 'undefined') return;
    listenersInstalled = true;
    document.addEventListener('input', holdPartialYear, true);
    document.addEventListener('change', holdPartialYear, true);
    document.addEventListener('focusout', clearPartialYear, true);
}

function yearOf(input: DateInput): number | null {
    const match = /^(\d{4})-\d{2}-\d{2}$/.exec(input.value);
    return match ? Number(match[1]) : null;
}

function isPartialDateInput(target: EventTarget | null): target is DateInput {
    return target instanceof HTMLInputElement && target.type === 'date';
}

function holdPartialYear(event: Event): void {
    if (!isPartialDateInput(event.target)) return;
    const input = event.target;
    const year = yearOf(input);
    if (year === null || year >= 1000) {
        unfinishedYears.delete(input);
        delete (input as unknown as { value?: string }).value;
        return;
    }
    unfinishedYears.set(input, input.value);
    protectControlledValue(input);
    event.preventDefault();
    event.stopPropagation();
    event.stopImmediatePropagation();
}

function protectControlledValue(input: DateInput): void {
    if (Object.prototype.hasOwnProperty.call(input, 'value')) return;
    const descriptor = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value');
    if (!descriptor?.get || !descriptor.set) return;
    Object.defineProperty(input, 'value', {
        configurable: true,
        get() { return descriptor.get!.call(this); },
        set(next: string) {
            if (unfinishedYears.has(input) && next !== descriptor.get!.call(input)) return;
            descriptor.set!.call(this, next);
        },
    });
}

function clearPartialYear(event: Event): void {
    if (!isPartialDateInput(event.target)) return;
    const input = event.target;
    if (!unfinishedYears.has(input)) return;
    unfinishedYears.delete(input);
    delete (input as unknown as { value?: string }).value;
    const descriptor = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value');
    descriptor?.set?.call(input, '');
    input.dispatchEvent(new Event('input', { bubbles: true }));
}

/** Stop a save when a date field in its own UI scope already has an error. */
export function blockDateErrors(event: Event, store: DateStore, scope: Element): boolean {
    const visibleIds = new Set(Array.from(scope.querySelectorAll<HTMLElement>('[data-widget-id]'))
        .map((element) => element.dataset.widgetId).filter((id): id is string => !!id));
    const invalidId = Object.entries(store.getState().widget.errors ?? {}).find(([id, errors]) =>
        errors.length > 0 && visibleIds.has(id) && widgetConfig(id)?.widget === 'date')?.[0];
    if (!invalidId) return false;
    store.dispatch(setTouched({ widgetId: invalidId, touched: true }));
    event.preventDefault();
    event.stopPropagation();
    event.stopImmediatePropagation();
    const field = Array.from(scope.querySelectorAll<HTMLElement>('[data-widget-id]'))
        .find((element) => element.dataset.widgetId === invalidId);
    field?.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
    field?.querySelector<HTMLElement>('input, select, textarea, button')?.focus({ preventScroll: true });
    return true;
}
