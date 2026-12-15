<script lang="ts">
	import { createEventDispatcher, getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	const dispatch = createEventDispatcher();
	const i18n = getContext<Writable<I18n>>('i18n');

	import XMark from '$lib/components/icons/XMark.svelte';
	import AdvancedParams from '../Settings/Advanced/AdvancedParams.svelte';
	import Valves from '$lib/components/chat/Controls/Valves.svelte';
	import FileItem from '$lib/components/common/FileItem.svelte';
	import Collapsible from '$lib/components/common/Collapsible.svelte';
	import ChatMemory from './ChatMemory.svelte';
	import type { MemoryPolicyOverride, ResolvedMemoryPolicy } from '$lib/utils/memory';

	import { config, user, settings } from '$lib/stores';
	export let models = [];
	export let chatFiles = [];
	export let params: Record<string, any> = {};
	export let onParamChange: (key: string, value: unknown) => void = () => {};
	export let embed = false;
	// This chat's memory sources; kept apart from the model parameters below.
	export let memoryPolicy: ResolvedMemoryPolicy | null = null;
	export let memoryOverrides: MemoryPolicyOverride = {};
	export let memoryChatId: string | null = null;
	export let memoryDisabled = false;
	export let onMemoryPolicyChange: (
		overrides: MemoryPolicyOverride
	) => void | Promise<void> = () => {};

	// Persist collapsible section open/close state
	const getOpen = (key: string, fallback = true): boolean => {
		const v = localStorage.getItem(`chatControls.${key}`);
		return v !== null ? v === 'true' : fallback;
	};
	const setOpen = (key: string) => (open: boolean) => {
		localStorage.setItem(`chatControls.${key}`, String(open));
	};

	let showFiles = getOpen('files');
	let showValves = getOpen('valves', false);
	let showSystemPrompt = getOpen('systemPrompt');
	let showAdvancedParams = false;
	let showMemory = getOpen('memory', true);

	const compactSectionButtonClass =
		'w-full py-1 text-xs font-normal text-base-500 hover:text-base-900 dark:text-base-400 dark:hover:text-base-100 transition cursor-pointer select-none';
	const systemPromptTextareaClass =
		'w-full resize-vertical rounded-lg border border-base-100/50 bg-base-50/40 px-2 py-1.5 text-xs text-base-700 outline-hidden transition-colors placeholder:text-base-300 focus:border-blue-400 dark:border-base-0/[0.04] dark:bg-base-0/[0.03] dark:text-base-300 dark:placeholder:text-base-700 dark:focus:border-blue-500';
	const compactSystemPromptTextareaClass =
		'w-full resize-vertical appearance-none bg-transparent py-1 text-xs outline-hidden focus:bg-transparent disabled:bg-transparent';
</script>

<div class=" dark:text-base-0">
	{#if !embed}
		<div class=" flex items-center justify-between dark:text-base-100 mb-2">
			<div class=" text-md self-center">{$i18n.t('Controls')}</div>
			<button
				class="self-center"
				aria-label={$i18n.t('Close chat controls')}
				on:click={() => {
					dispatch('close');
				}}
			>
				<XMark className="size-3.5" />
			</button>
		</div>
	{/if}

	{#if $user?.role === 'admin' || ($user?.permissions.chat?.controls ?? true)}
		<div class="space-y-1 dark:text-base-200 text-sm py-0.5 px-0.5">
			{#if chatFiles.length > 0}
				<Collapsible
					title={$i18n.t('Files')}
					bind:open={showFiles}
					onChange={setOpen('files')}
					buttonClassName={compactSectionButtonClass}
					chevronClassName="size-2.5"
					chevronStrokeWidth="2"
				>
					<div class="flex flex-col gap-1 pt-1 pb-1 text-xs" slot="content">
						{#each chatFiles as file, fileIdx}
							<FileItem
								className="w-full"
								item={file}
								edit={true}
								url={file?.url ? file.url : null}
								name={file.name}
								type={file.type}
								size={file?.size}
								dismissible={true}
								small={true}
								on:dismiss={() => {
									// Remove the file from the chatFiles array

									chatFiles.splice(fileIdx, 1);
									chatFiles = chatFiles;
								}}
								on:click={() => {
									console.log(file);
								}}
							/>
						{/each}
					</div>
				</Collapsible>
			{/if}

			{#if ($config?.features?.enable_tools || $config?.features?.enable_functions) && ($user?.role === 'admin' || ($user?.permissions.chat?.valves ?? true))}
				<Collapsible
					bind:open={showValves}
					onChange={setOpen('valves')}
					title={$i18n.t('Valves')}
					buttonClassName={compactSectionButtonClass}
					chevronClassName="size-2.5"
					chevronStrokeWidth="2"
				>
					<div class="pt-1 pb-1 text-xs" slot="content">
						<Valves show={showValves} />
					</div>
				</Collapsible>
			{/if}

			{#if $user?.role === 'admin' || ($user?.permissions.chat?.system_prompt ?? true)}
				<Collapsible
					title={$i18n.t('System Prompt')}
					bind:open={showSystemPrompt}
					onChange={setOpen('systemPrompt')}
					buttonClassName={compactSectionButtonClass}
					chevronClassName="size-2.5"
					chevronStrokeWidth="2"
				>
					<div class="pt-1 pb-1" slot="content">
						<textarea
							bind:value={params.system}
							on:change={() => onParamChange('system', params.system)}
							class={($settings?.highContrastMode ?? false)
								? systemPromptTextareaClass
								: compactSystemPromptTextareaClass}
							rows="3"
							placeholder={$i18n.t('Enter system prompt')}
							aria-label={$i18n.t('System Prompt')}
						/>
					</div>
				</Collapsible>
			{/if}

			{#if $user?.role === 'admin' || ($user?.permissions.chat?.params ?? true)}
				<Collapsible
					title={$i18n.t('Advanced Params')}
					bind:open={showAdvancedParams}
					buttonClassName={compactSectionButtonClass}
					chevronClassName="size-2.5"
					chevronStrokeWidth="2"
				>
					<div
						class="pt-1 pb-1 text-xs [&_label]:truncate [&_label]:pb-1 [&_label]:-mb-1 [&_label+div]:shrink-0 [&_.inline-tooltip_label]:cursor-help!"
						slot="content"
					>
						<div class="[&>div]:space-y-0 [&>div>div]:py-0">
							<AdvancedParams
								admin={$user?.role === 'admin'}
								custom={true}
								bind:params
								{onParamChange}
							/>
						</div>
					</div>
				</Collapsible>
			{/if}
		</div>
	{/if}

	<!-- Memory is a per-chat setting of its own, not an advanced model parameter. -->
	{#if memoryPolicy && $config?.features?.enable_memories && ($user?.role === 'admin' || ($user?.permissions?.features?.memories ?? true))}
		<div class="space-y-1 py-0.5 px-0.5 text-sm">
			<Collapsible
				title={$i18n.t('Memory')}
				bind:open={showMemory}
				onChange={setOpen('memory')}
				buttonClassName={compactSectionButtonClass}
				chevronClassName="size-2.5"
				chevronStrokeWidth="2"
			>
				<div class="pt-1 pb-1" slot="content">
					<ChatMemory
						policy={memoryPolicy}
						overrides={memoryOverrides}
						chatId={memoryChatId}
						disabled={memoryDisabled}
						onChange={onMemoryPolicyChange}
					/>
				</div>
			</Collapsible>
		</div>
	{/if}
</div>
