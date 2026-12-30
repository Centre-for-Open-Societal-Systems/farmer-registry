'use client';

import { useCallback, useEffect, useState } from 'react';
import { useSelector } from 'react-redux';
import {
    MultiCalendarDatePicker,
    formatInCalendar,
    getValueByPath,
    isGregorianCalendar,
    parseCalendarInputToGregorianISO,
    resolveCalendar,
    useBaseWidget,
    useWidgetContext,
    type BaseWidgetConfig,
    type WidgetRootState,
} from '@openg2p/registry-widgets';

type Config = BaseWidgetConfig;

/** Parse a native YYYY-MM-DD value without Date's 0..99 year remapping. */
export function parseGregorianDateInput(input: string): string | null {
    const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(input);
    if (!match) return null;
    const year = Number(match[1]);
    const month = Number(match[2]);
    const day = Number(match[3]);
    const date = new Date(0);
    date.setFullYear(year, month - 1, day);
    date.setHours(0, 0, 0, 0);
    return date.getFullYear() === year && date.getMonth() === month - 1 && date.getDate() === day
        ? `${match[1]}-${match[2]}-${match[3]}`
        : null;
}

function todayISO(): string {
    const date = new Date();
    return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
}

export function dateRangeError(
    day: string,
    minimum: string | undefined,
    maximum: string | undefined,
    constraint: string | undefined,
    today = todayISO(),
): 'dateMustBeInPast' | 'dateMustBeInFuture' | 'dateMustBeOnOrAfter' | 'dateMustBeOnOrBefore' | null {
    if (constraint === 'past-only' && day > today) return 'dateMustBeInPast';
    if (constraint === 'future-only' && day < today) return 'dateMustBeInFuture';
    if (minimum && day < minimum) return 'dateMustBeOnOrAfter';
    if (maximum && day > maximum) return 'dateMustBeOnOrBefore';
    return null;
}

function mergeMin(a?: string, b?: string): string | undefined {
    if (!a) return b;
    if (!b) return a;
    return a > b ? a : b;
}

function mergeMax(a?: string, b?: string): string | undefined {
    if (!a) return b;
    if (!b) return a;
    return a < b ? a : b;
}

function resolveBound(value: unknown): string | undefined {
    if (typeof value !== 'string') return undefined;
    return parseGregorianDateInput(value.slice(0, 10)) ?? undefined;
}

/** OAN date field: preserve native Gregorian years and avoid unstable error effects. */
export function OanDateInputWidget({ config }: { config: Config }) {
    const base = useBaseWidget({ config });
    const { t } = useWidgetContext();
    const formValues = useSelector((state: WidgetRootState) => state.widget.values);
    const [manual, setManual] = useState('');
    const format = config['widget-data-format'] ?? {};
    const options = config['widget-data-options'] ?? {};
    const dateFormat = String(format.dateFormat ?? 'YYYY-MM-DD');
    const calendar = resolveCalendar(format.calendar);
    const gregorian = isGregorianCalendar(calendar);
    const inputMethod = String(format.inputMethod ?? 'picker');
    const value = resolveBound(base.value);
    const fieldMin = options.minDateField ? resolveBound(getValueByPath(formValues, options.minDateField)) : undefined;
    const fieldMax = options.maxDateField ? resolveBound(getValueByPath(formValues, options.maxDateField)) : undefined;
    const staticMin = options.minDate === 'today' ? todayISO() : options.minDate;
    const staticMax = options.maxDate === 'today' ? todayISO() : options.maxDate;
    const minimum = mergeMin(format.dateConstraint === 'future-only' ? todayISO() : undefined, mergeMin(staticMin, fieldMin));
    const maximum = mergeMax(format.dateConstraint === 'past-only' ? todayISO() : undefined, mergeMax(staticMax, fieldMax));
    const constraint = String(format.dateConstraint ?? 'any');
    const rangeError = useCallback((day: string) => dateRangeError(day, minimum, maximum, constraint), [minimum, maximum, constraint]);
    const rangeMessage = useCallback((day: string, minOrMax?: string) => {
        const key = rangeError(day);
        if (!key) return [];
        const configured = key === 'dateMustBeOnOrAfter' ? options.minDateMessage : key === 'dateMustBeOnOrBefore' ? options.maxDateMessage : undefined;
        if (configured) return [t?.(configured) ?? configured];
        const bound = minOrMax ?? (key === 'dateMustBeOnOrAfter' ? minimum : key === 'dateMustBeOnOrBefore' ? maximum : undefined);
        return [t?.(key, bound ? { date: bound } : undefined) ?? key];
    }, [options.maxDateMessage, options.minDateMessage, rangeError, t]);

    const currentError = value ? rangeError(value) : null;
    useEffect(() => {
        if (!currentError) return;
        const message = rangeMessage(value ?? '');
        if (base.error[0] !== message[0]) base.setError?.(message);
    }, [base.error, base.setError, currentError, rangeMessage, value]);

    const setDay = useCallback((day: string | null) => {
        base.onChange(day);
        base.setError?.(day ? rangeMessage(day) : []);
    }, [base.onChange, base.setError, rangeMessage]);

    const display = value ? gregorian ? formatGregorian(value, dateFormat) : formatInCalendar(value, calendar, dateFormat) : '';
    const onTextChange = (text: string) => {
        setManual(text);
        const day = gregorian
            ? parseManualGregorian(text, dateFormat)
            : parseCalendarInputToGregorianISO(text, calendar, dateFormat) || null;
        if (day) setDay(day);
        else if (!text) setDay(null);
    };
    const onBlur = () => {
        if (manual && !(gregorian && inputMethod === 'picker')) {
            const day = gregorian
                ? parseManualGregorian(manual, dateFormat)
                : parseCalendarInputToGregorianISO(manual, calendar, dateFormat) || null;
            setManual(day && !gregorian ? formatInCalendar(day, calendar, dateFormat) : day ?? '');
            setDay(day);
        }
        setManual('');
        base.onBlur();
    };
    const minAttr = minimum;
    const maxAttr = maximum;
    const labelKey = String(config['widget-label'] ?? '');
    const label = labelKey ? t?.(labelKey) ?? labelKey : '';
    const showPicker = !gregorian && (inputMethod === 'picker' || inputMethod === 'hybrid');
    const showManual = gregorian || inputMethod === 'manual' || inputMethod === 'hybrid';
    const errors = base.error;

    if (config['widget-readonly']) return <div className="mb-[10px] DateDisplayWidget flex flex-col sm:flex-row sm:items-start" data-widget-id={base.widgetId}>
        {label && <div className="text-base owt-field-label font-medium md:min-w-[120px] sm:pr-4 mb-1 sm:mb-0">{label}:</div>}
        <div className="flex-1 text-base owt-text font-medium">{display || '-'}</div>
    </div>;

    return <div className="mb-[10px]" data-widget-id={base.widgetId}><div className="flex flex-col sm:flex-row sm:items-start">
        {label && <label className="text-base font-medium owt-field-label md:min-w-[120px] sm:pr-4 sm:pt-1 mb-1 sm:mb-0">{label}{base.isRequired ? ' *' : ''}</label>}
        <div className="flex-1 min-w-0 flex flex-col gap-1">
            {showPicker && <MultiCalendarDatePicker value={value ?? ''} calendar={calendar} locale={format.locale ?? 'en'} minDate={minimum} maxDate={maximum} disabled={!base.isEnabled} placeholder={dateFormat} hasError={errors.length > 0} onChange={(day) => setDay(day || null)} onBlur={base.onBlur} />}
            {showManual && <input type={gregorian && inputMethod === 'picker' ? 'date' : 'text'} value={gregorian && inputMethod === 'picker' ? value ?? '' : manual || display} onChange={(event) => {
                const text = event.target.value;
                if (gregorian && inputMethod === 'picker') setDay(parseGregorianDateInput(text));
                else onTextChange(text);
            }} onBlur={onBlur} onFocus={() => { if (!(gregorian && inputMethod === 'picker')) setManual(display); }} disabled={!base.isEnabled} min={gregorian && inputMethod === 'picker' ? minAttr : undefined} max={gregorian && inputMethod === 'picker' ? maxAttr : undefined} placeholder={dateFormat} className={`w-full sm:w-[180px] max-w-full h-[30px] px-3 owt-shadow-sm ${errors.length ? 'border-red-500' : ''}`} />}
            {errors.length > 0 && <p className="owt-field-error text-sm mt-1" role="alert">{errors[0]}</p>}
        </div>
    </div></div>;
}

function formatGregorian(day: string, pattern: string): string {
    const [year, month, date] = day.split('-');
    return pattern.replace(/YYYY/g, year).replace(/MM/g, month).replace(/DD/g, date);
}

function parseManualGregorian(input: string, pattern: string): string | null {
    const dayAt = pattern.indexOf('DD');
    const monthAt = pattern.indexOf('MM');
    const yearAt = pattern.indexOf('YYYY');
    if (dayAt < 0 || monthAt < 0 || yearAt < 0) return parseGregorianDateInput(input);
    const day = input.slice(dayAt, dayAt + 2);
    const month = input.slice(monthAt, monthAt + 2);
    const year = input.slice(yearAt, yearAt + 4);
    return parseGregorianDateInput(`${year}-${month}-${day}`);
}
