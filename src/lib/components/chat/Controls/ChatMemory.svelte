<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { toast } from 'svelte-sonner';

	import { deleteMemoryById, getMemories } from '$lib/apis/memories';
	import { isSavedChatId } from '$lib/utils/chatId';
	import Switch from '$lib/components/common/Switch.svelte';
	import SettingsSelect from '$lib/components/common/SettingsSelect.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import MemoryModal from '$lib/components/chat/Settings/Personalization/MemoryModal.svelte';
	import MemoryList from '$lib/components/chat/Settings/Personalization/MemoryList.svelte';
	import {
		folderMemoryTarget,
		isMemoryOverridden,
		withMemoryOverride,
		type MemoryPolicyOverride,
		type ResolvedMemoryPolicy,
		type MemoryWriteTarget
	} from '$lib/utils/memory';

	const i18n = getContext<Writable<I18n>>('i18n');

	/** What this chat ends up using, with every source's default already applied. */
	export let policy: ResolvedMemoryPolicy;
	/** What this chat stores: only the sources it overrides. */
	export let overrides: MemoryPolicyOverride = {};
	export let chatId: string | null = null;
	export let disabled = false;
	export let onChange: (overrides: MemoryPolicyOverride) => void | Promise<void> = () => {};

	type Memory = {
		id: string;
		content: string;
		type?: string;
		path?: string | null;
		chat_id?: string | null;
		updated_at?: number;
	};

	// One row per source, outermost folder first.
	$: rows = [
		{
			key: 'account',
			label: $i18n.t('settings.personal.personalization.memory.account.label'),
			enabled: policy.account,
			overridden: isMemoryOverridden(overrides, 'account')
		},
		...policy.folders.map((folder) => ({
			key: folder.id,
			label: $i18n.t('chat.memory.folder.label', { name: folder.name }),
			enabled: folder.enabled,
			overridden: isMemoryOverridden(overrides, folder.id)
		})),
		{
			key: 'chat',
			label: $i18n.t('settings.personal.personalization.memory.chat.label'),
			enabled: policy.chat,
			overridden: isMemoryOverridden(overrides, 'chat')
		}
	];

	const set = (key: string, value: boolean) => onChange(withMemoryOverride(overrides, key, value));
	const reset = (key: string) => onChange(withMemoryOverride(overrides, key, null));

	let writeTarget = '';
	$: writeTarget = policy.write_target ?? '';
	const targetLabel = (target: MemoryWriteTarget): string => {
		if (target === 'chat')
			return $i18n.t('settings.personal.personalization.memory.writeTarget.chat');
		if (target === 'account')
			return $i18n.t('settings.personal.personalization.memory.writeTarget.account');
		const folder = policy.folders.find((item) => folderMemoryTarget(item.id) === target);
		return $i18n.t('settings.personal.personalization.memory.writeTarget.folder', {
			name: folder?.name ?? target.slice('folder:'.length)
		});
	};

	let memories: Memory[] = [];
	let loading = true;
	let showMemoryModal = false;
	let selectedMemory: Memory | null = null;
	let showDeleteConfirm = false;

	let loadToken = 0;
	$: savedChatId = isSavedChatId(chatId) ? chatId : null;
	// This chat's own memories; other sources are managed in Personalization and the folder's settings.
	const loadMemoriesFor = async (id: string | null) => {
		const token = ++loadToken;
		if (!id) {
			memories = [];
			loading = false;
			return;
		}
		loading = true;
		const all: Memory[] =
			(await getMemories(localStorage.token).catch((error) => {
				toast.error(`${error}`);
				return [];
			})) ?? [];
		if (token !== loadToken) return;
		memories = all
			.filter((memory) => memory.chat_id === id)
			.sort((a, b) => (b.updated_at ?? 0) - (a.updated_at ?? 0));
		loading = false;
	};
	$: loadMemoriesFor(savedChatId);
</script>

<p class="pb-1 text-[0.6875rem] leading-4 text-base-500 dark:text-base-400">
	{$i18n.t('chat.memory.description')}
</p>

{#each rows as row (row.key)}
	<div class="flex min-h-6 items-center justify-between gap-2 py-0.5">
		<label
			for="chat-memory-{row.key}"
			class="min-w-0 flex-1 truncate text-xs text-base-700 dark:text-base-300"
			title={row.label}
		>
			{row.label}
		</label>
		<div class="flex shrink-0 items-center gap-1.5">
			{#if row.overridden}
				<button
					type="button"
					class="text-[0.6875rem] text-base-500 underline decoration-dotted underline-offset-2 hover:text-base-800 disabled:opacity-50 dark:text-base-400 dark:hover:text-base-200"
					{disabled}
					on:click={() => reset(row.key)}
				>
					{$i18n.t('chat.memory.reset')}
				</button>
			{:else}
				<span class="text-[0.6875rem] text-base-400 dark:text-base-600">
					{$i18n.t('Default')}: {$i18n.t(row.enabled ? 'Enabled' : 'Disabled')}
				</span>
			{/if}
			<Switch
				id="chat-memory-{row.key}"
				ariaLabel={row.label}
				bind:state={row.enabled}
				{disabled}
				on:change={() => set(row.key, row.enabled)}
			/>
		</div>
	</div>
{/each}

<div
	class="flex min-h-6 items-center justify-between gap-2 border-t border-base-100/50 py-1 dark:border-base-0/[0.04]"
>
	<label
		for="chat-memory-write-target"
		class="min-w-0 flex-1 truncate text-xs text-base-700 dark:text-base-300"
	>
		{$i18n.t('settings.personal.personalization.memory.writeTarget.label')}
	</label>
	<SettingsSelect
		id="chat-memory-write-target"
		bind:value={writeTarget}
		{disabled}
		on:change={() =>
			onChange({ ...overrides, write_target: (writeTarget as MemoryWriteTarget) || null })}
	>
		{#if !policy.write_target}
			<option value="">{$i18n.t('Disabled')}</option>
		{/if}
		<option value="chat" disabled={!policy.chat || !savedChatId}>
			{targetLabel('chat')}
		</option>
		<option value="account" disabled={!policy.account}>
			{targetLabel('account')}
		</option>
		{#each policy.folders as folder (folder.id)}
			<option value={folderMemoryTarget(folder.id)} disabled={!folder.enabled}>
				{targetLabel(folderMemoryTarget(folder.id))}
			</option>
		{/each}
	</SettingsSelect>
</div>

{#if policy.chat}
	<div class="border-t border-base-100/50 pt-1 dark:border-base-0/[0.04]">
		<div class="flex items-center justify-between">
			<div class="text-xs text-base-600 dark:text-base-400">
				{$i18n.t('chat.memory.chatMemories')}
				{#if !loading}<span class="ms-1 text-base-400 dark:text-base-600">{memories.length}</span
					>{/if}
			</div>
			{#if savedChatId}
				<button
					type="button"
					class="text-xs text-base-500 underline hover:text-base-900 disabled:opacity-50 dark:text-base-500 dark:hover:text-base-0"
					{disabled}
					on:click={() => {
						selectedMemory = null;
						showMemoryModal = true;
					}}
				>
					{$i18n.t('Add Memory')}
				</button>
			{/if}
		</div>

		{#if !savedChatId}
			<p class="py-1.5 text-[0.6875rem] text-base-400 dark:text-base-600">
				{$i18n.t('chat.memory.noChatYet')}
			</p>
		{:else if loading}
			<div class="flex min-h-10 items-center justify-center">
				<Spinner className="size-4" />
			</div>
		{:else if memories.length === 0}
			<p class="py-1.5 text-[0.6875rem] text-base-400 dark:text-base-600">
				{$i18n.t('No memories in this chat yet.')}
			</p>
		{:else}
			<MemoryList
				{memories}
				onEdit={(memory) => {
					selectedMemory = memory;
					showMemoryModal = true;
				}}
				onRemove={(memory) => {
					selectedMemory = memory;
					showDeleteConfirm = true;
				}}
			/>
		{/if}
	</div>
{/if}

<MemoryModal
	bind:show={showMemoryModal}
	memory={selectedMemory as any}
	chatId={savedChatId}
	on:save={() => loadMemoriesFor(savedChatId)}
/>

<ConfirmDialog
	title={$i18n.t('Delete Memory?')}
	show={showDeleteConfirm}
	on:confirm={async () => {
		if (!selectedMemory) return;
		const deleted = await deleteMemoryById(localStorage.token, selectedMemory.id).catch((error) => {
			toast.error(`${error}`);
			return null;
		});
		if (deleted) {
			toast.success($i18n.t('Memory deleted successfully'));
			await loadMemoriesFor(savedChatId);
		}
		showDeleteConfirm = false;
	}}
	on:cancel={() => {
		showDeleteConfirm = false;
	}}
>
	<div class="flex-1 text-sm text-base-500">
		{$i18n.t('Are you sure you want to delete this memory? This action cannot be undone.')}
	</div>
</ConfirmDialog>
