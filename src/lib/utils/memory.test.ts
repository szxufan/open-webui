import { describe, expect, it } from 'vitest';
import {
	buildMemoryFolderChain,
	memoryDefaults,
	normalizeMemoryPolicyOverride,
	resolveMemoryPolicy,
	withMemoryOverride,
	type MemoryDefaults,
	type MemoryFolderSource,
	type MemoryPolicyOverride
} from './memory';

const CHAT = '11111111-1111-4111-8111-111111111111';

const folders = [
	{ id: 'root', name: 'Root', parent_id: null },
	{ id: 'parent', name: 'Parent', parent_id: 'root' },
	{
		id: 'child',
		name: 'Child',
		parent_id: 'parent',
		data: { memory_policy: { default_enabled: true } }
	},
	{ id: 'sibling', name: 'Sibling', parent_id: 'root' }
];

describe('memoryDefaults', () => {
	it('turns off account memory and turns on chat memory by default', () => {
		expect(memoryDefaults(undefined)).toEqual({ account: false, chat: true, write_target: 'chat' });
	});

	it('ignores the old boolean memory setting', () => {
		expect(memoryDefaults({ memory: true })).toEqual(memoryDefaults(undefined));
		expect(memoryDefaults({ memory: false })).toEqual(memoryDefaults(undefined));
	});

	it('fills in only what the user left unset', () => {
		expect(memoryDefaults({ memory_policy: { account: true, write_target: 'account' } })).toEqual({
			account: true,
			chat: true,
			write_target: 'account'
		});
	});

	it('keeps the folder target, which each chat resolves to its own folder', () => {
		expect(memoryDefaults({ memory_policy: { write_target: 'folder' } })).toEqual({
			account: false,
			chat: true,
			write_target: 'folder'
		});
	});
});

describe('normalizeMemoryPolicyOverride', () => {
	it('drops values of the wrong shape', () => {
		expect(
			normalizeMemoryPolicyOverride({
				account: 'yes',
				chat: false,
				folders: { a: true, b: 'no' },
				write_target: 'folder:'
			})
		).toEqual({ account: null, chat: false, folders: { a: true }, write_target: null });
	});
});

describe('buildMemoryFolderChain', () => {
	it('lists the chain outermost first with each folder default', () => {
		expect(buildMemoryFolderChain(folders, 'child')).toEqual([
			{ id: 'root', name: 'Root', defaultEnabled: false },
			{ id: 'parent', name: 'Parent', defaultEnabled: false },
			{ id: 'child', name: 'Child', defaultEnabled: true }
		]);
	});

	it('ignores the old folder-only flag', () => {
		expect(
			buildMemoryFolderChain([{ id: 'legacy', data: { memory: 'folder' } }], 'legacy')
		).toEqual([{ id: 'legacy', name: 'legacy', defaultEnabled: false }]);
		expect(
			buildMemoryFolderChain(
				[{ id: 'legacy', data: { memory: 'folder', memory_policy: { default_enabled: true } } }],
				'legacy'
			)
		).toEqual([{ id: 'legacy', name: 'legacy', defaultEnabled: true }]);
	});

	it('leaves out siblings and ends at a missing parent', () => {
		expect(buildMemoryFolderChain(folders, 'sibling').map((folder) => folder.id)).toEqual([
			'root',
			'sibling'
		]);
		expect(buildMemoryFolderChain(folders, 'missing')).toEqual([]);
		expect(buildMemoryFolderChain(folders, null)).toEqual([]);
	});

	it('stops on a parent loop', () => {
		const loop = [
			{ id: 'a', parent_id: 'b' },
			{ id: 'b', parent_id: 'a' }
		];
		expect(
			buildMemoryFolderChain(loop, 'a')
				.map((folder) => folder.id)
				.sort()
		).toEqual(['a', 'b']);
	});
});

describe('resolveMemoryPolicy', () => {
	const defaults = memoryDefaults(undefined);
	const chain = buildMemoryFolderChain(folders, 'child');

	it('uses only chat memory when nothing is overridden', () => {
		const policy = resolveMemoryPolicy({
			defaults,
			folderSources: chain,
			overrides: {},
			chatId: CHAT
		});
		expect(policy).toMatchObject({ account: false, chat: true, write_target: 'chat' });
		expect(policy.folders.map((folder) => [folder.id, folder.enabled])).toEqual([
			['root', false],
			['parent', false],
			['child', true]
		]);
	});

	it('lets the chat override each source on its own', () => {
		const policy = resolveMemoryPolicy({
			defaults,
			folderSources: chain,
			overrides: { account: true, chat: false, folders: { parent: true, child: false } },
			chatId: CHAT
		});
		expect(policy).toMatchObject({ account: true, chat: false, enabled: true });
		expect(policy.folders.map((folder) => [folder.id, folder.enabled, folder.overridden])).toEqual([
			['root', false, false],
			['parent', true, true],
			['child', false, true]
		]);
	});

	it('follows a folder default that changes while the chat has no override', () => {
		const changed = chain.map((folder) =>
			folder.id === 'root' ? { ...folder, defaultEnabled: true } : folder
		);
		const policy = resolveMemoryPolicy({
			defaults,
			folderSources: changed,
			overrides: {},
			chatId: CHAT
		});
		expect(policy.folders.find((folder) => folder.id === 'root')?.enabled).toBe(true);
	});

	it('drops overrides for folders no longer in the chain', () => {
		const policy = resolveMemoryPolicy({
			defaults,
			folderSources: buildMemoryFolderChain(folders, 'sibling'),
			overrides: { folders: { child: true } },
			chatId: CHAT
		});
		expect(policy.folders.map((folder) => folder.id)).toEqual(['root', 'sibling']);
		expect(policy.folders.every((folder) => !folder.enabled)).toBe(true);
	});

	it('only writes to an enabled source and falls back to the chat', () => {
		expect(
			resolveMemoryPolicy({ defaults, folderSources: chain, overrides: {}, chatId: CHAT })
				.write_target
		).toBe('chat');
		expect(
			resolveMemoryPolicy({
				defaults,
				folderSources: chain,
				overrides: { account: true, write_target: 'account' },
				chatId: CHAT
			}).write_target
		).toBe('account');
		// The account is off, so the account target is unusable.
		expect(
			resolveMemoryPolicy({
				defaults,
				folderSources: chain,
				overrides: { write_target: 'account' },
				chatId: CHAT
			}).write_target
		).toBe('chat');
		expect(
			resolveMemoryPolicy({
				defaults,
				folderSources: chain,
				overrides: { write_target: 'folder:parent' },
				chatId: CHAT
			}).write_target
		).toBe('chat');
		expect(
			resolveMemoryPolicy({
				defaults,
				folderSources: chain,
				overrides: { write_target: 'folder:child' },
				chatId: CHAT
			}).write_target
		).toBe('folder:child');
	});

	it('resolves "folder" to the folder the chat itself is in', () => {
		const folderDefaults: MemoryDefaults = { ...defaults, write_target: 'folder' };
		const writeTarget = (
			folderSources: MemoryFolderSource[],
			overrides: MemoryPolicyOverride = {},
			chatId: string | null = CHAT
		) =>
			resolveMemoryPolicy({ defaults: folderDefaults, folderSources, overrides, chatId })
				.write_target;

		// The chat's own folder is on, so that is the target.
		expect(writeTarget(chain)).toBe('folder:child');

		// Its own folder is off: it falls back to the chat, not to a parent that happens to be on.
		expect(writeTarget(buildMemoryFolderChain(folders, 'parent'))).toBe('chat');
		expect(writeTarget(chain, { folders: { child: false, parent: true } })).toBe('chat');
		expect(
			writeTarget(buildMemoryFolderChain(folders, 'parent'), { folders: { parent: true } })
		).toBe('folder:parent');

		// A chat outside every folder writes to itself.
		expect(writeTarget([])).toBe('chat');

		// A chat that names another folder in its chain still gets that one.
		expect(writeTarget(chain, { folders: { parent: true }, write_target: 'folder:parent' })).toBe(
			'folder:parent'
		);
	});

	it('never adds memory when the chat source is off and no other target is usable', () => {
		const policy = resolveMemoryPolicy({
			defaults,
			folderSources: chain,
			overrides: { chat: false, account: true, write_target: 'folder:parent' },
			chatId: CHAT
		});
		expect(policy.write_target).toBeNull();
		expect(policy.enabled).toBe(true);
	});

	it('does not write chat memory for a temporary or missing chat', () => {
		expect(
			resolveMemoryPolicy({
				defaults,
				folderSources: chain,
				overrides: {},
				chatId: 'temporary:1:a'
			}).write_target
		).toBeNull();
		expect(
			resolveMemoryPolicy({ defaults, folderSources: chain, overrides: {}, chatId: null })
				.write_target
		).toBeNull();
	});

	it('reports nothing enabled when every source is off', () => {
		const policy = resolveMemoryPolicy({
			defaults,
			folderSources: chain,
			overrides: { chat: false, folders: { child: false } },
			chatId: CHAT
		});
		expect(policy.enabled).toBe(false);
	});
});

describe('withMemoryOverride', () => {
	it('sets and clears a folder override without touching the original', () => {
		const original = { folders: { parent: true } };
		const off = withMemoryOverride(original, 'child', false);
		expect(off.folders).toEqual({ parent: true, child: false });
		expect(original.folders).toEqual({ parent: true });
		expect(withMemoryOverride(off, 'child', null).folders).toEqual({ parent: true });
	});

	it('sets and clears the account and chat overrides', () => {
		const policy = withMemoryOverride(withMemoryOverride({}, 'account', true), 'chat', false);
		expect(policy).toMatchObject({ account: true, chat: false });
		expect(withMemoryOverride(policy, 'account', null).account).toBeNull();
	});
});
