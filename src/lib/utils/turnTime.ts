// Hidden HTML comment prepended to WebUI user messages so the model sees the send time
// while the UI keeps rendering clean user text. Historical messages replay it verbatim from
// DB/history, keeping the prompt prefix stable for provider prefix caching.
export const TURN_TIME_COMMENT_RE = /^<!--\s*current_time:[^\n]*?-->/;
const LEADING_TURN_TIME_PREFIX_RE = /^<!--\s*current_time:[^\n]*?-->(?:\n{1,2})?/;
export const TURN_TIME_INTERVAL_SECONDS = 3600;

type PriorMessage = {
	role?: string;
	content?: unknown;
	timestamp?: number;
};

export const hasTurnTimePrefix = (content: unknown): content is string =>
	typeof content === 'string' && TURN_TIME_COMMENT_RE.test(content);

export const stripTurnTimePrefix = (content: string): string => {
	if (typeof content !== 'string') return content;
	return content.replace(LEADING_TURN_TIME_PREFIX_RE, '');
};

export const extractTurnTimePrefix = (content: string): string => {
	if (typeof content !== 'string') return '';
	const comment = content.match(TURN_TIME_COMMENT_RE)?.[0];
	return comment ? `${comment}\n\n` : '';
};

const getDateParts = (date: Date, timeZone?: string) => {
	const formatter = new Intl.DateTimeFormat('en-CA', {
		...(timeZone ? { timeZone } : {}),
		year: 'numeric',
		month: '2-digit',
		day: '2-digit',
		hour: '2-digit',
		minute: '2-digit',
		hourCycle: 'h23'
	});
	const parts: Record<string, string> = {};
	for (const part of formatter.formatToParts(date)) {
		if (part.type !== 'literal') parts[part.type] = part.value;
	}
	return parts;
};

const formatWithFallbackTimeZone = <T>(timeZone: string | undefined, fn: (tz?: string) => T): T => {
	try {
		return fn(timeZone || undefined);
	} catch {
		// Unknown IANA timezone: fall back to the runtime's local timezone.
		return fn(undefined);
	}
};

const getLocalDateKey = (timestampSec: number, timeZone?: string): string =>
	formatWithFallbackTimeZone(timeZone, (tz) => {
		const p = getDateParts(new Date(timestampSec * 1000), tz);
		return `${p.year}-${p.month}-${p.day}`;
	});

const getUtcOffsetLabel = (date: Date, timeZone?: string): string =>
	formatWithFallbackTimeZone(timeZone, (tz) => {
		const name =
			new Intl.DateTimeFormat('en-US', {
				...(tz ? { timeZone: tz } : {}),
				timeZoneName: 'longOffset'
			})
				.formatToParts(date)
				.find((part) => part.type === 'timeZoneName')?.value ?? 'GMT';

		if (name === 'GMT' || name === 'UTC') return 'UTC+00:00';
		const match = name.match(/([+-])(\d{1,2})(?::?(\d{2}))?/);
		if (!match) return name.replace(/^GMT/, 'UTC');
		const [, sign, hours, minutes = '00'] = match;
		return `UTC${sign}${hours.padStart(2, '0')}:${minutes}`;
	});

export const formatTurnTimePrefix = (timestampSec: number, timeZone?: string): string => {
	const date = new Date(timestampSec * 1000);
	return formatWithFallbackTimeZone(timeZone, (tz) => {
		const p = getDateParts(date, tz);
		const offset = getUtcOffsetLabel(date, tz);
		return `<!-- current_time: ${p.year}-${p.month}-${p.day} ${p.hour}:${p.minute} ${offset} -->\n\n`;
	});
};

export const buildUserTurnContent = (
	content: string,
	timestampSec: number,
	priorMessages: PriorMessage[] = [],
	timeZone?: string
): string => {
	if (typeof content !== 'string' || content.trim() === '' || hasTurnTimePrefix(content)) {
		return content;
	}

	let lastAnnotatedTimestamp: number | undefined;
	for (let i = priorMessages.length - 1; i >= 0; i--) {
		const message = priorMessages[i];
		if (
			message?.role === 'user' &&
			typeof message.content === 'string' &&
			hasTurnTimePrefix(message.content) &&
			typeof message.timestamp === 'number' &&
			Number.isFinite(message.timestamp)
		) {
			lastAnnotatedTimestamp = message.timestamp;
			break;
		}
	}

	if (lastAnnotatedTimestamp !== undefined) {
		const elapsed = timestampSec - lastAnnotatedTimestamp;
		const crossedDay =
			getLocalDateKey(timestampSec, timeZone) !== getLocalDateKey(lastAnnotatedTimestamp, timeZone);
		if (elapsed < TURN_TIME_INTERVAL_SECONDS && !crossedDay) {
			return content;
		}
	}

	return `${formatTurnTimePrefix(timestampSec, timeZone)}${content}`;
};
