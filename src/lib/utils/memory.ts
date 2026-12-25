import { isSavedChatId } from '$lib/utils/chatId';

/**
 * Where a chat adds new memories: its own scope, the account, or a folder in its chain.
 * `folder` is the folder the chat itself is in, resolved per chat; `folder:<id>` names one.
 */
export type MemoryWriteTarget = 'chat' | 'account' | 'folder' | `folder:${string}`;

/** What a chat stores. A missing or null value keeps that source at its default. */
export type MemoryPolicyOverride = {
	account?: boolean | null;
	chat?: boolean | null;
	folders?: Record<string, boolean>;
	write_target?: MemoryWriteTarget | null;
};

/** The account-wide defaults a user sets in Personalization. */
export type MemoryDefaults = {
	account: boolean;
	chat: boolean;
	write_target: MemoryWriteTarget;
};

/** One folder in a chat's chain, outermost first, with the default it gives its own memories. */
export type MemoryFolderSource = {
	id: string;
	name: string;
	defaultEnabled: boolean;
};

export type ResolvedMemoryPolicy = {
	account: boolean;
	chat: boolean;
	folders: { id: string; name: string; enabled: boolean; overridden: boolean }[];
	/** Always concrete: `folder` has been replaced by the chat's own folder. */
	write_target: MemoryWriteTarget | null;
	/** Whether any source is on, so memory is requested for this chat at all. */
	enabled: boolean;
};

export const DEFAULT_MEMORY_POLICY: MemoryDefaults = {
	account: false,
	chat: true,
	write_target: 'chat'
};

export const folderMemoryTarget = (folderId: string): MemoryWriteTarget =>
	`${FOLDER_TARGET_PREFIX}${folderId}`;

const optionalBool = (value: unknown): boolean | null =>
	typeof value === 'boolean' ? value : null;

const FOLDER_TARGET_PREFIX = 'folder:';

const writeTarget = (value: unknown): MemoryWriteTarget | null =>
	typeof value === 'string' &&
	(value === 'chat' ||
		value === 'account' ||
		value === 'folder' ||
		(value.startsWith(FOLDER_TARGET_PREFIX) && value.length > FOLDER_TARGET_PREFIX.length))
		? (value as MemoryWriteTarget)
		: null;

/** Shape-only cleanup of a stored or requested policy. */
export const normalizeMemoryPolicyOverride = (raw: unknown): MemoryPolicyOverride => {
	if (!raw || typeof raw !== 'object') return {};
	const source = raw as Record<string, unknown>;
	const folders: Record<string, boolean> = {};
	if (source.folders && typeof source.folders === 'object') {
		for (const [folderId, enabled] of Object.entries(source.folders as Record<string, unknown>)) {
			if (typeof enabled === 'boolean') folders[folderId] = enabled;
		}
	}
	return {
		account: optionalBool(source.account),
		chat: optionalBool(source.chat),
		folders,
		write_target: writeTarget(source.write_target)
	};
};

/** The user's defaults, with an administrator's defaults filling in what the user left unset. */
export const memoryDefaults = (
	settings: Record<string, any> | undefined | null
): MemoryDefaults => {
	const own = normalizeMemoryPolicyOverride(settings?.memory_policy);
	const account = own.account ?? false;
	const chat = own.chat ?? true;
	return {
		account,
		chat,
		write_target: own.write_target ?? DEFAULT_MEMORY_POLICY.write_target
	};
};

export const folderMemoryDefault = (
	folder: { data?: Record<string, any> | null } | null | undefined
): boolean => folder?.data?.memory_policy?.default_enabled === true;

/** A chat's folders from the outermost to its own. A folder missing from the list, or a loop, ends the chain. */
export const buildMemoryFolderChain = (
	folders: { id: string; name?: string; parent_id?: string | null; data?: Record<string, any> }[],
	folderId: string | null | undefined
): MemoryFolderSource[] => {
	const byId = new Map(folders.map((folder) => [folder.id, folder]));
	const chain: MemoryFolderSource[] = [];
	const seen = new Set<string>();
	let current = folderId ? byId.get(folderId) : undefined;
	while (current && !seen.has(current.id)) {
		seen.add(current.id);
		chain.push({
			id: current.id,
			name: current.name ?? current.id,
			defaultEnabled: folderMemoryDefault(current)
		});
		current = current.parent_id ? byId.get(current.parent_id) : undefined;
	}
	return chain.reverse();
};

const usableTarget = (
	target: MemoryWriteTarget | null,
	policy: { account: boolean; chat: boolean; folderIds: string[] },
	chatId: string | null | undefined
): target is MemoryWriteTarget => {
	if (target === 'chat') return policy.chat && isSavedChatId(chatId);
	if (target === 'account') return policy.account;
	return target !== null && policy.folderIds.includes(target.slice(FOLDER_TARGET_PREFIX.length));
};

/** Which sources this chat uses: its own overrides where set, otherwise the defaults above it. */
export const resolveMemoryPolicy = ({
	defaults,
	folderSources,
	overrides,
	chatId
}: {
	defaults: MemoryDefaults;
	folderSources: MemoryFolderSource[];
	overrides: MemoryPolicyOverride | null | undefined;
	chatId: string | null | undefined;
}): ResolvedMemoryPolicy => {
	const override = overrides ?? {};
	const account = override.account ?? defaults.account;
	const chat = override.chat ?? defaults.chat;
	const folders = folderSources.map((folder) => ({
		id: folder.id,
		name: folder.name,
		enabled: override.folders?.[folder.id] ?? folder.defaultEnabled,
		overridden: override.folders?.[folder.id] !== undefined
	}));
	const folderIds = folders.filter((folder) => folder.enabled).map((folder) => folder.id);

	// The write target has to be an enabled source; one that is not falls back to the chat, never to a wider scope.
	const scope = { account, chat, folderIds };
	let target = override.write_target ?? defaults.write_target;
	// `folder` follows the chat: its own folder, the innermost of the chain.
	if (target === 'folder') {
		const own = folderSources[folderSources.length - 1];
		target = own ? folderMemoryTarget(own.id) : null;
	}
	if (!usableTarget(target, scope, chatId)) target = 'chat';
	return {
		account,
		chat,
		folders,
		write_target: usableTarget(target, scope, chatId) ? target : null,
		enabled: account || chat || folderIds.length > 0
	};
};

/** Whether the chat overrides this source's default. `key` is `account`, `chat` or a folder id. */
export const isMemoryOverridden = (
	overrides: MemoryPolicyOverride | null | undefined,
	key: string
): boolean => {
	if (!overrides) return false;
	if (key === 'account' || key === 'chat')
		return overrides[key] !== undefined && overrides[key] !== null;
	return overrides.folders?.[key] !== undefined;
};

/** Set one source for this chat; `null` returns it to its default. */
export const withMemoryOverride = (
	overrides: MemoryPolicyOverride | null | undefined,
	key: string,
	value: boolean | null
): MemoryPolicyOverride => {
	const next = normalizeMemoryPolicyOverride(overrides);
	if (key === 'account' || key === 'chat') {
		next[key] = value;
	} else {
		next.folders = { ...next.folders };
		if (value === null) delete next.folders[key];
		else next.folders[key] = value;
	}
	return next;
};
