import { describe, expect, it } from 'vitest';
import {
	buildUserTurnContent,
	extractTurnTimePrefix,
	formatTurnTimePrefix,
	hasTurnTimePrefix,
	stripTurnTimePrefix
} from './turnTime';

const at = (iso: string) => Math.floor(Date.parse(iso) / 1000);
const TZ = 'Asia/Shanghai';

const annotatedUser = (iso: string, text = 'hi') => {
	const ts = at(iso);
	return { role: 'user', content: buildUserTurnContent(text, ts, [], TZ), timestamp: ts };
};

describe('turnTime', () => {
	it('formats a standard HTML comment prefix with minute precision and UTC offset', () => {
		const ts = at('2026-12-23T14:30:45+08:00');
		expect(formatTurnTimePrefix(ts, TZ)).toBe(
			'<!-- current_time: 2026-12-23 14:30 UTC+08:00 -->\n\n'
		);
		expect(formatTurnTimePrefix(at('2026-12-23T14:30:45Z'), 'America/New_York')).toBe(
			'<!-- current_time: 2026-12-23 09:30 UTC-05:00 -->\n\n'
		);
	});

	it('injects on first turn and uses midnight 00 hour formatting', () => {
		const ts = at('2026-12-23T00:05:00+08:00');
		const result = buildUserTurnContent('你好', ts, [], TZ);
		expect(result).toBe('<!-- current_time: 2026-12-23 00:05 UTC+08:00 -->\n\n你好');
		expect(result.startsWith('<!-- current_time:')).toBe(true);
	});

	it('skips turns less than 1h after last annotated message and injects once >= 1h', () => {
		const first = annotatedUser('2026-12-23T12:00:00+08:00');
		const secondContent = buildUserTurnContent(
			'second',
			at('2026-12-23T12:59:59+08:00'),
			[first],
			TZ
		);
		expect(secondContent).toBe('second');

		const second = {
			role: 'user',
			content: secondContent,
			timestamp: at('2026-12-23T12:50:00+08:00')
		};
		// 70 minutes after last *annotated* turn (12:00 -> 13:10), even though only 20m after previous user msg.
		const thirdContent = buildUserTurnContent(
			'third',
			at('2026-12-23T13:10:00+08:00'),
			[first, second],
			TZ
		);
		expect(hasTurnTimePrefix(thirdContent)).toBe(true);

		// Exactly 3600s boundary.
		expect(
			buildUserTurnContent('boundary', at('2026-12-23T13:00:00+08:00'), [first], TZ)
		).toContain('<!-- current_time: 2026-12-23 13:00 UTC+08:00 -->');
	});

	it('injects across local midnight even when under 1h apart', () => {
		const first = annotatedUser('2026-12-23T23:50:00+08:00');
		const next = buildUserTurnContent(
			'after midnight',
			at('2026-12-24T00:20:00+08:00'),
			[first],
			TZ
		);
		expect(next).toBe('<!-- current_time: 2026-12-24 00:20 UTC+08:00 -->\n\nafter midnight');
	});

	it('is idempotent and ignores non-annotated user messages', () => {
		const ts = at('2026-12-23T12:00:00+08:00');
		const once = buildUserTurnContent('hello', ts, [], TZ);
		expect(buildUserTurnContent(once, ts + 7200, [], TZ)).toBe(once);

		// An un-annotated user message in between does not block first-annotation detection.
		const prior = [
			{ role: 'user', content: 'plain', timestamp: ts + 10 },
			{ role: 'assistant', content: 'reply', timestamp: ts + 20 }
		];
		expect(hasTurnTimePrefix(buildUserTurnContent('next', ts + 30, prior, TZ))).toBe(true);
	});

	it('strips and extracts only its own leading marker, leaving user HTML comments alone', () => {
		const prefix = formatTurnTimePrefix(at('2026-12-23T12:00:00+08:00'), TZ);
		const body = '<!-- user own note -->\n正文';
		expect(stripTurnTimePrefix(`${prefix}${body}`)).toBe(body);
		expect(extractTurnTimePrefix(`${prefix}${body}`)).toBe(prefix);
		expect(stripTurnTimePrefix(body)).toBe(body);
		expect(extractTurnTimePrefix(body)).toBe('');
	});

	it('does not decorate empty text (image-only messages)', () => {
		const ts = at('2026-12-23T12:00:00+08:00');
		expect(buildUserTurnContent('', ts, [], TZ)).toBe('');
		expect(buildUserTurnContent('   ', ts, [], TZ)).toBe('   ');
	});
});
