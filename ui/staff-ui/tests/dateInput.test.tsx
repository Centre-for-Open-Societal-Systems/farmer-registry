import { act, createElement } from 'react';
import { Provider } from 'react-redux';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { WidgetProvider, createWidgetStore, getValueByPath, setValues, type WidgetStore } from '@openg2p/registry-widgets';
import { createRoot, type Root } from 'react-dom/client';
import { dateRangeError, OanDateInputWidget, parseGregorianDateInput } from '../overrides/src/oan/widgets/DateInputWidget';

const ROOT = 'a1a4d25a-1cd4-4356-abac-985a0b3c6bcd';
const translate = (key: string, options?: { date?: string }) => options?.date ? `${key}: ${options.date}` : key;
let mounted: Root | undefined;

async function mountDate() {
    const store: WidgetStore = createWidgetStore();
    const config = {
        widget: 'date', 'widget-id': 'birth_date', 'widget-label': 'birth_date',
        'widget-data-path': `${ROOT}.birth_date`, 'widget-type': 'input',
        'widget-data-format': { calendar: 'gregory', dateFormat: 'DD/MM/YYYY', dateConstraint: 'past-only' },
        'widget-data-options': { maxDate: 'today', minDate: '1900-01-01' },
    };
    const root = document.createElement('div');
    document.body.append(root);
    mounted = createRoot(root);
    await act(async () => mounted!.render(createElement(Provider as never, { store }, createElement(
        WidgetProvider as never,
        { store, t: translate },
        createElement(OanDateInputWidget as never, { config }),
    ))));
    return { store, root };
}

afterEach(() => {
    act(() => mounted?.unmount());
    document.body.replaceChildren();
    mounted = undefined;
    vi.useRealTimers();
});

describe('OAN date input', () => {
    it('keeps a native four digit Gregorian year instead of applying Date years 0 through 99 rules', () => {
        expect(parseGregorianDateInput('0001-10-05')).toBe('0001-10-05');
        expect(parseGregorianDateInput('0019-10-05')).toBe('0019-10-05');
        expect(parseGregorianDateInput('0198-10-05')).toBe('0198-10-05');
        expect(parseGregorianDateInput('1985-10-05')).toBe('1985-10-05');
        expect(new Date(5, 9, 5).getFullYear()).toBe(1905); // upstream parseDate's constructor behavior
    });

    it('shows a range error without dispatching a repeating validation update', async () => {
        vi.useFakeTimers({ toFake: ['Date'] });
        vi.setSystemTime(new Date(2026, 11, 6, 10, 0, 0));
        const { store, root } = await mountDate();
        act(() => store.dispatch(setValues({ [ROOT]: { birth_date: '1985-10-05' } } as never)));
        expect(getValueByPath(store.getState().widget.values, `${ROOT}.birth_date`)).toBe('1985-10-05');
        act(() => store.dispatch(setValues({ [ROOT]: { birth_date: '1700-01-01' } } as never)));
        expect(getValueByPath(store.getState().widget.values, `${ROOT}.birth_date`)).toBe('1700-01-01');
        expect(root.querySelector('[role=alert]')?.textContent).toContain('dateMustBeOnOrAfter: 1900-01-01');
    });

    it('rejects future and pre-minimum days without an error-state feedback loop', () => {
        expect(dateRangeError('1700-01-01', '1900-01-01', '2026-12-06', 'past-only', '2026-12-06')).toBe('dateMustBeOnOrAfter');
        expect(dateRangeError('2027-01-01', '1900-01-01', '2026-12-06', 'past-only', '2026-12-06')).toBe('dateMustBeInPast');
        expect(dateRangeError('2030-01-01', '1900-01-01', '2026-12-06', 'past-only', '2026-12-06')).toBe('dateMustBeInPast');
    });
});
