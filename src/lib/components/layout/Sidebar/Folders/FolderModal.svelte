<script lang="ts">
	import { getContext, createEventDispatcher, onMount, onDestroy, tick } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';

	import Collapsible from '$lib/components/common/Collapsible.svelte';
	import ModelSettingsLabel from '$lib/components/workspace/Models/ModelSettingsLabel.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Modal from '$lib/components/common/Modal.svelte';
	import AccessButton from '$lib/components/common/AccessButton.svelte';
	import FolderShareModal from './FolderShareModal.svelte';
	import FolderMemories from './FolderMemories.svelte';
	import EmojiPicker from '$lib/components/common/EmojiPicker.svelte';
	import Emoji from '$lib/components/common/Emoji.svelte';
	import FolderIcon from '$lib/components/icons/Folder.svelte';
	import SparklesIcon from '$lib/components/icons/Sparkles.svelte';
	import SettingsAlt from '$lib/components/icons/SettingsAlt.svelte';
	import Face from '$lib/components/icons/Face.svelte';
	import ChevronLeft from '$lib/components/icons/ChevronLeft.svelte';
	import XMark from '../icons/XMark.svelte';

	import { toast } from 'svelte-sonner';
	import { page } from '$app/stores';
	import { goto } from '$app/navigation';
	import { baseModels, user, config, settings, imageModels } from '$lib/stores';
	import { getModels } from '$lib/apis';
	import ModelSelector from '$lib/components/chat/ModelSelector/Selector.svelte';
	import FolderOpen from '$lib/components/icons/FolderOpen.svelte';
	import MachineMenu from '$lib/components/chat/MessageInput/MachineMenu.svelte';
	import ChevronDown from '$lib/components/icons/ChevronDown.svelte';
	import { writable } from 'svelte/store';

	import Textarea from '$lib/components/common/Textarea.svelte';
	import Knowledge from '$lib/components/workspace/Models/Knowledge.svelte';
	import { getFolderById } from '$lib/apis/folders';
	import { imageGenerations, getImageModels } from '$lib/apis/images';
	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import { machineIdOf } from '$lib/utils/machines';
	const i18n = getContext<Writable<I18n>>('i18n');

	export let show = false;
	/** Returns true once saved; otherwise the form stays open. */
	export let onSubmit: Function = (e) => {};

	export let folderId = null;
	export let parentId = null;
	export let edit = false;

	let folder: any = null;
	let name = '';
	let meta: {
		background_image_url: string | null;
		avatar_url: string | null;
		avatar_prompt: string;
		avatar_style: string;
		avatar_style_custom: string;
		avatar_llm_model: string;
		avatar_image_model: string;
		icon: string;
		[key: string]: unknown;
	} = {
		background_image_url: null,
		avatar_url: null,
		avatar_prompt: '',
		avatar_style: 'flat',
		avatar_style_custom: '',
		avatar_llm_model: '',
		avatar_image_model: '',
		icon: ''
	};
	let data = {
		description: '',
		model_ids: [] as string[],
		machine_id: '',
		working_directory: '',
		system_prompt: '',
		files: []
	};

	let loading = false;
	let avatarGenerating = false;
	let avatarExtracting = false;
	let avatarRunId = 0;
	let selectedTab = 'general';
	let showAccessModal = false;
	let showAdvanced = false;
	let showDirectoryPicker = false;
	let machineModels = [];
	let modelsLoading = false;
	let modelRequest = 0;
	let modelTimer: ReturnType<typeof setTimeout>;

	const loadMachineModels = (visible: boolean, machineId: string, cwd: string) => {
		const request = ++modelRequest;
		clearTimeout(modelTimer);
		machineModels = [];
		modelsLoading = visible && !!machineId;
		if (!modelsLoading) return;

		modelTimer = setTimeout(async () => {
			try {
				const available = await getModels(localStorage.token, false, false, {
					machineId,
					cwd: cwd.trim()
				});
				if (request === modelRequest) machineModels = available;
			} catch (error) {
				if (request === modelRequest) toast.error(`${error}`);
			} finally {
				if (request === modelRequest) modelsLoading = false;
			}
		}, 250);
	};

	// The composer's machine menu picks the folder's default machine.
	const folderMachine = writable<string | null>(null);
	$: folderMachine.set(data.machine_id || null);
	const folderMachineSelection = {
		subscribe: folderMachine.subscribe,
		set: (id: string | null) => {
			if ((id ?? '') === data.machine_id) return;
			data.machine_id = id ?? '';
			data.working_directory = '';
			data.model_ids = data.model_ids.filter((modelId) => !modelId.startsWith('agent:'));
		}
	};

	$: modelMachineId = data.machine_id;
	$: modelDirectory = data.working_directory;
	$: loadMachineModels(show, modelMachineId, modelDirectory);
	$: folderModels = modelMachineId ? machineModels : $baseModels;

	onDestroy(() => {
		clearTimeout(modelTimer);
		modelRequest++;
	});

	$: canGenerateAvatar =
		!!$config?.features?.enable_image_generation &&
		($user?.role === 'admin' || !!$user?.permissions?.features?.image_generation);

	$: avatarBusy = avatarGenerating || avatarExtracting;

	// Agent models need the machine context of a chat request, which the avatar prompt
	// extraction call does not carry, so only regular models are offered here.
	$: avatarLlmModelOptions = folderModels.filter((m) => !m.id.startsWith('agent:'));

	$: avatarImageModelOptions = (() => {
		const available = ($imageModels ?? []).filter((m) => m.image_generation);
		const multiConnection = new Set(available.map((m) => m.connection_id)).size > 1;
		const options = available.map((m) => ({
			value: m.id,
			label: multiConnection ? `${m.name} (${m.connection_name})` : m.name
		}));
		if (meta.avatar_image_model && !options.some((opt) => opt.value === meta.avatar_image_model)) {
			options.unshift({ value: meta.avatar_image_model, label: $i18n.t('Unavailable') });
		}
		return options;
	})();

	const AVATAR_STYLE_OPTIONS = [
		{
			key: 'flat',
			labelKey: 'Flat Illustration',
			fragment:
				'clean modern flat vector illustration, bold simple geometric shapes, crisp outlines, minimal shading, vibrant solid colors'
		},
		{
			key: '3d',
			labelKey: '3D Cartoon',
			fragment:
				'cute soft 3D character render, stylized clay vinyl toy material, smooth rounded shapes, soft studio lighting, high quality 3D render'
		},
		{
			key: 'pixel',
			labelKey: 'Pixel Art',
			fragment:
				'retro 16-bit pixel art sprite, crisp visible pixels, limited harmonious color palette, clean silhouette'
		},
		{
			key: 'anime',
			labelKey: 'Anime',
			fragment:
				'anime style portrait, clean delicate lineart, cel shading, expressive eyes, vibrant colors'
		},
		{
			key: 'line',
			labelKey: 'Minimal Icon',
			fragment:
				'minimalist flat vector icon, simple geometric silhouette, thick rounded lines, limited two or three color palette, modern app icon'
		},
		{
			key: 'ink',
			labelKey: 'Ink Wash',
			fragment:
				'Chinese ink wash and watercolor illustration, expressive brush strokes, subtle mineral color washes, artistic negative space'
		},
		{
			key: 'portrait',
			labelKey: 'Studio Portrait',
			fragment:
				'professional studio portrait photography, shot on 85mm lens, soft diffused studio lighting, clean neutral solid backdrop, sharp focus, natural realistic skin texture'
		},
		{
			key: 'film',
			labelKey: 'Film Photography',
			fragment:
				'analog film photography, Kodak Portra 400 film stock, warm nostalgic color tones, fine natural film grain, soft organic daylight, authentic vintage feel'
		},
		{
			key: 'candid',
			labelKey: 'Lifestyle Photo',
			fragment:
				'candid lifestyle portrait photography, natural window or outdoor daylight, shallow depth of field with creamy bokeh background, relaxed authentic mood, realistic photographic detail'
		},
		{
			key: 'bw',
			labelKey: 'Black & White',
			fragment:
				'classic black and white fine-art portrait photography, dramatic directional lighting, rich deep blacks and bright highlights, strong tonal contrast, monochrome photograph'
		},
		{
			key: 'cinematic',
			labelKey: 'Cinematic',
			fragment:
				'cinematic movie still photography, moody atmospheric lighting, subtle teal and warm amber color grading, shallow depth of field, subtle film grain, photorealistic cinematic look'
		},
		{ key: 'custom', labelKey: 'Custom', fragment: '' }
	];

	const AVATAR_PHOTO_STYLE_KEYS = ['portrait', 'film', 'candid', 'bw', 'cinematic'];
	$: isAvatarPhotoStyle = AVATAR_PHOTO_STYLE_KEYS.includes(meta.avatar_style);

	const getAvatarStyleFragment = () => {
		if (meta.avatar_style === 'custom') {
			return (meta.avatar_style_custom ?? '').trim() || AVATAR_STYLE_OPTIONS[0].fragment;
		}
		return (
			AVATAR_STYLE_OPTIONS.find((opt) => opt.key === meta.avatar_style)?.fragment ||
			AVATAR_STYLE_OPTIONS[0].fragment
		);
	};

	const AVATAR_PROMPT_EXTRACTOR_SYSTEM = `You convert an AI assistant's system prompt into a subject description for a profile avatar.
Extract ONLY the persona/role archetype and domain mood. Ignore and discard ALL behavioral instructions, rules, workflows, tools, constraints, output formats, examples, and formatting requirements in the system prompt.
Write ONE English paragraph (30-50 words) describing a concrete, drawable visual subject:
- A recognizable character, animal mascot, robot, or object emblem (headshot/bust or icon subject)
- Specific visual appearance: colors, shapes, outfit or ONE small symbolic prop hinting at its domain
- Do NOT specify an art style or medium (no flat, 3D, pixel, anime, watercolor, or background words); art style is applied separately
- Subject must not contain text, letters, words, numbers, watermarks, UI screenshots, or documents
Return ONLY the subject description text. No JSON, no markdown, no quotes, no commentary.`;

	const getAvatarSourcePersona = () =>
		(data.system_prompt ?? '').trim() ||
		[name.trim(), (data.description ?? '').trim()].filter(Boolean).join(' - ');

	const extractAvatarPrompt = async (runId: number): Promise<string> => {
		const persona = getAvatarSourcePersona();
		if (!persona) {
			throw new Error($i18n.t('Please enter a system prompt or folder name first.'));
		}

		const preferredModelId =
			(meta.avatar_llm_model && !meta.avatar_llm_model.startsWith('agent:')
				? meta.avatar_llm_model
				: '') || data.model_ids?.find((id) => !!id && !id.startsWith('agent:'));
		const settingsDefaultId = ($config?.default_models ?? '').split(',')[0]?.trim();
		const modelId =
			preferredModelId ||
			(settingsDefaultId && $baseModels.some((m) => m.id === settingsDefaultId)
				? settingsDefaultId
				: '') ||
			$baseModels.find((m) => !m.id.startsWith('agent:'))?.id ||
			'';
		if (!modelId) {
			throw new Error($i18n.t('No model available to extract the avatar prompt.'));
		}

		const res = await fetch(`${WEBUI_API_BASE_URL}/chat/completions`, {
			method: 'POST',
			headers: {
				'Content-Type': 'application/json',
				Authorization: `Bearer ${localStorage.token}`
			},
			body: JSON.stringify({
				model: modelId,
				stream: false,
				messages: [
					{
						role: 'system',
						content:
							AVATAR_PROMPT_EXTRACTOR_SYSTEM +
							(isAvatarPhotoStyle
								? '\n- The result will be a realistic photograph: describe a photogenic real-world subject (a person with a specific look, hairstyle and clothing, or a real animal/object in a fitting real-world setting) with realistic materials and textures, not a cartoon mascot or logo emblem'
								: '')
					},
					{
						role: 'user',
						content: `Assistant name: ${name.trim() || 'Assistant'}\nDescription: ${(data.description ?? '').trim()}\nSystem prompt:\n${persona.slice(0, 6000)}`
					}
				]
			})
		});
		const json = await res.json().catch(() => null);
		if (runId !== avatarRunId) return '';
		if (!res.ok) {
			throw new Error(
				(typeof json?.detail === 'string' && json.detail) ||
					$i18n.t('Failed to extract avatar prompt')
			);
		}
		const content = json?.choices?.[0]?.message?.content;
		const prompt = (typeof content === 'string' ? content : '')
			.trim()
			.replace(/^```[\w-]*\s*/i, '')
			.replace(/\s*```$/, '')
			.replace(/^["'“”‘’]+|["'“”‘’]+$/g, '')
			.trim();
		if (!prompt) throw new Error($i18n.t('Failed to extract avatar prompt'));
		return prompt;
	};

	const extractAvatarPromptHandler = async () => {
		if (avatarBusy) return false;
		const runId = ++avatarRunId;
		avatarExtracting = true;
		try {
			const prompt = await extractAvatarPrompt(runId);
			if (prompt) meta = { ...meta, avatar_prompt: prompt };
			return !!prompt;
		} catch (error) {
			if (runId === avatarRunId) {
				const msg = error instanceof Error ? error.message : `${error || ''}`;
				toast.error(msg || $i18n.t('Failed to extract avatar prompt'));
			}
			return false;
		} finally {
			if (runId === avatarRunId) avatarExtracting = false;
		}
	};

	const generateAvatar = async () => {
		if (avatarBusy) return;

		let prompt = (meta.avatar_prompt ?? '').trim();
		const runId = ++avatarRunId;
		avatarGenerating = true;
		try {
			// Two-step pipeline: LLM turns system prompt into a visual prompt first;
			// the image model only ever receives that visual prompt, never raw system rules.
			if (!prompt) {
				avatarExtracting = true;
				prompt = await extractAvatarPrompt(runId);
				avatarExtracting = false;
				if (!prompt || runId !== avatarRunId) return;
				meta = { ...meta, avatar_prompt: prompt };
			}

			const base = prompt.replace(/[.\s]+$/, '');
			const style = getAvatarStyleFragment();
			const imagePrompt = isAvatarPhotoStyle
				? `${base}, ${style}, square profile photo, head-and-shoulders framing, sharp focus, no text, no letters, no numbers, no watermark`
				: `${base}, ${style}, square profile avatar icon, centered composition, simple clean background, high contrast, no text, no letters, no numbers, no watermark`;
			const result = await imageGenerations(
				localStorage.token,
				imagePrompt,
				meta.avatar_image_model || undefined
			);
			if (runId !== avatarRunId) return;
			const url = result?.[0]?.url;
			if (url) {
				meta = { ...meta, avatar_url: url };
			} else {
				toast.error($i18n.t('Failed to generate avatar'));
			}
		} catch (error) {
			if (runId === avatarRunId) {
				const msg = error instanceof Error ? error.message : `${error || ''}`;
				toast.error(msg || $i18n.t('Failed to generate avatar'));
			}
		} finally {
			if (runId === avatarRunId) {
				avatarGenerating = false;
				avatarExtracting = false;
			}
		}
	};

	const submitHandler = async () => {
		loading = true;

		if ((data?.files ?? []).some((file) => file.status === 'uploading')) {
			toast.error($i18n.t('Please wait until all files are uploaded.'));
			loading = false;
			return;
		}

		// Check folder max file count limit
		const maxFileCount = $config?.features?.folder_max_file_count ?? '';
		if (maxFileCount && (data?.files ?? []).length > maxFileCount) {
			toast.error(
				$i18n.t('Maximum number of files per folder is {{max}}.', { max: maxFileCount ?? 0 })
			);
			loading = false;
			return;
		}

		const saved = await onSubmit({
			name,
			meta,
			// Sharing saves separately; do not overwrite its mode with the editor's snapshot.
			data: {
				description: data.description.trim(),
				model_ids: data.model_ids,
				machine_id: data.machine_id || null,
				working_directory: data.machine_id ? data.working_directory.trim() || null : null,
				system_prompt: data.system_prompt,
				files: data.files
			},
			parent_id: edit ? undefined : parentId
		});
		if (saved) show = false;
		loading = false;
	};

	const init = async () => {
		folder = null;
		if (folderId) {
			folder = await getFolderById(localStorage.token, folderId).catch((error) => {
				toast.error(`${error}`);
				return null;
			});
			if (!folder) return;

			name = folder.name;
			meta = {
				background_image_url: null,
				icon: '',
				...folder.meta,
				avatar_url: folder.meta?.avatar_url ?? null,
				avatar_prompt: folder.meta?.avatar_prompt ?? '',
				avatar_style: folder.meta?.avatar_style || 'flat',
				avatar_style_custom: folder.meta?.avatar_style_custom ?? '',
				avatar_llm_model: folder.meta?.avatar_llm_model ?? '',
				avatar_image_model: folder.meta?.avatar_image_model ?? ''
			};
			data = {
				system_prompt: '',
				files: [],
				...folder.data,
				description: folder.data?.description ?? '',
				model_ids: folder.data?.model_ids ?? [],
				machine_id: machineIdOf(folder.data) ?? '',
				working_directory: folder.data?.working_directory ?? ''
			};
		}

		if (canGenerateAvatar && $imageModels === null) {
			imageModels.set(await getImageModels(localStorage.token).catch(() => []));
		}

		focusInput();
	};

	const focusInput = async () => {
		await tick();
		const input = document.getElementById('folder-name') as HTMLInputElement;
		if (input) {
			input.focus();
			input.select();
		}
	};

	$: if (show) {
		init();
	}
	const tabButtonClass = (active: boolean) =>
		`flex items-center gap-1.5 h-7 px-2 md:w-full shrink-0 rounded-lg text-xs text-start transition-colors duration-75 ${
			active
				? 'font-medium text-base-900 dark:text-base-0 bg-base-50 dark:bg-base-0/[0.04]'
				: 'text-base-600 hover:text-base-700 dark:text-base-400 dark:hover:text-base-300'
		}`;

	$: showPersonalization =
		edit &&
		!!folderId &&
		$config?.features?.enable_memories &&
		($user?.role === 'admin' || ($user?.permissions?.features?.memories ?? true));

	$: if (!show) {
		avatarRunId++;
		selectedTab = 'general';
		showAccessModal = false;
		showAdvanced = false;
		showDirectoryPicker = false;
		avatarGenerating = false;
		avatarExtracting = false;
	}

	$: if (!show && !edit) {
		name = '';
		meta = {
			background_image_url: null,
			avatar_url: null,
			avatar_prompt: '',
			avatar_style: 'flat',
			avatar_style_custom: '',
			avatar_llm_model: '',
			avatar_image_model: '',
			icon: ''
		};
		data = {
			description: '',
			model_ids: [],
			machine_id: '',
			working_directory: '',
			system_prompt: '',
			files: []
		};
	}
</script>

<Modal
	ariaLabel={edit ? $i18n.t('Edit Folder') : $i18n.t('Create Folder')}
	size={showPersonalization ? 'lg' : 'md'}
	className="bg-base-0 dark:bg-base-900 rounded-3xl {showPersonalization
		? 'flex flex-col md:flex-row overflow-hidden md:h-[36rem] md:min-h-0 max-h-[calc(100dvh-1.5rem)]'
		: ''}"
	bind:show
>
	{#if showPersonalization}
		<nav
			class="shrink-0 min-w-0 md:min-h-0 flex flex-col border-b md:border-b-0 md:border-e border-base-100/30 dark:border-base-0/[0.02] md:w-[12rem]"
		>
			<div class="flex items-center gap-1 m-1 md:mb-0 shrink-0">
				<button
					class="flex flex-1 items-center gap-1.5 h-7 px-2 rounded-lg text-xs text-base-600 dark:text-base-500 hover:text-base-700 dark:hover:text-base-300 transition-colors duration-75"
					type="button"
					on:click={() => {
						show = false;
					}}
				>
					<ChevronLeft className="size-3" strokeWidth="2" />
					<span>{$i18n.t('Back')}</span>
				</button>
			</div>
			<div
				role="tablist"
				aria-label={$i18n.t('Edit Folder')}
				class="tabs scrollbar-none flex min-w-0 overflow-x-auto md:flex-col p-1 gap-px"
			>
				<button
					role="tab"
					aria-selected={selectedTab === 'general'}
					class={tabButtonClass(selectedTab === 'general')}
					on:click={() => (selectedTab = 'general')}
				>
					<SettingsAlt className="size-3.5" strokeWidth="2" />
					<span>{$i18n.t('General')}</span>
				</button>
				<button
					role="tab"
					aria-selected={selectedTab === 'personalization'}
					class={tabButtonClass(selectedTab === 'personalization')}
					on:click={() => (selectedTab = 'personalization')}
				>
					<Face className="size-3.5" strokeWidth="2" />
					<span>{$i18n.t('settings.personal.personalization.title')}</span>
				</button>
			</div>
		</nav>
	{/if}

	<div class={showPersonalization ? 'flex-1 min-w-0 min-h-0 flex flex-col' : ''}>
		<div class=" flex shrink-0 justify-between dark:text-base-300 px-4 pt-3 pb-1">
			<div class=" text-sm self-center">
				{#if showPersonalization}
					{selectedTab === 'personalization'
						? $i18n.t('settings.personal.personalization.title')
						: $i18n.t('General')}
				{:else if edit}
					{$i18n.t('Edit Folder')}
				{:else}
					{$i18n.t('Create Folder')}
				{/if}
			</div>
			<div class="flex items-center gap-1">
				{#if edit && folder && selectedTab === 'general' && ($user?.role === 'admin' || (folder.user_id === $user?.id && $user?.permissions?.sharing?.folders))}
					<AccessButton disabled={loading} on:click={() => (showAccessModal = true)} />
				{/if}
				{#if !showPersonalization}
					<button
						aria-label={$i18n.t('Close')}
						class="self-center rounded-lg py-1 text-base-500 transition hover:text-base-700 dark:text-base-400 dark:hover:text-base-200 px-0"
						on:click={() => {
							show = false;
						}}
					>
						<XMark className={'size-4'} />
					</button>
				{/if}
			</div>
		</div>

		{#if showPersonalization && folder && selectedTab === 'personalization'}
			<div class="flex-1 min-h-0 overflow-y-auto px-4 pb-4 dark:text-base-200">
				<FolderMemories {folder} />
			</div>
		{/if}

		<div
			class="flex flex-col md:flex-row w-full px-4 md:space-x-4 dark:text-base-200 {showPersonalization
				? 'flex-1 min-h-0 overflow-y-auto'
				: ''}"
			class:hidden={selectedTab !== 'general'}
		>
			<div class=" flex flex-col w-full sm:flex-row sm:justify-center sm:space-x-6">
				<form
					id="folder-form"
					class="flex flex-col w-full"
					on:submit|preventDefault={() => {
						submitHandler();
					}}
				>
					<div class="flex flex-col w-full mt-1">
						<label for="folder-name" class="block mb-1 text-xs text-base-500"
							>{$i18n.t('Folder Name')}</label
						>

						<div class="flex items-center gap-2">
							<EmojiPicker
								side="bottom"
								selected={meta.icon || null}
								onSubmit={(icon: string | null) => {
									meta = { ...meta, icon: icon ?? '' };
								}}
							>
								<button
									type="button"
									class="flex size-7 shrink-0 items-center justify-center rounded-full text-base-500 hover:bg-base-50/40 dark:text-base-400 dark:hover:bg-base-800/40"
									aria-label={$i18n.t('Change folder icon')}
									title={$i18n.t('Change folder icon')}
									disabled={loading}
								>
									{#if meta.icon}
										<Emoji shortCode={meta.icon} className="size-4" />
									{:else}
										<FolderIcon className="size-4" />
									{/if}
								</button>
							</EmojiPicker>
							<input
								id="folder-name"
								class="min-w-0 flex-1 text-sm bg-transparent placeholder:text-base-300 dark:placeholder:text-base-700 outline-hidden"
								type="text"
								bind:value={name}
								placeholder={$i18n.t('Enter folder name')}
								autocomplete="off"
							/>
						</div>
					</div>

					<div class="my-2">
						<label for="folder-description" class="mb-1 block text-xs text-base-500">
							{$i18n.t('Description')}
						</label>
						<Textarea
							id="folder-description"
							ariaLabel={$i18n.t('Description')}
							className="w-full text-sm bg-transparent placeholder:text-base-300 dark:placeholder:text-base-700 outline-hidden"
							placeholder={$i18n.t('Enter description')}
							maxSize={200}
							bind:value={data.description}
						/>
					</div>

					{#if $user?.role === 'admin' || ($user?.permissions.chat?.system_prompt ?? true)}
						<div class="my-2">
							<label for="folder-system-prompt" class="mb-1 block text-xs text-base-500">
								{$i18n.t('System Prompt')}
							</label>
							<Textarea
								id="folder-system-prompt"
								ariaLabel={$i18n.t('System Prompt')}
								className="w-full text-sm bg-transparent placeholder:text-base-300 dark:placeholder:text-base-700 outline-hidden"
								placeholder={$i18n.t(
									'Write your model system prompt content here\ne.g.) You are Mario from Super Mario Bros, acting as an assistant.'
								)}
								maxSize={200}
								bind:value={data.system_prompt}
							/>
						</div>
					{/if}

					{#if canGenerateAvatar || meta.avatar_url}
						<div class="my-2">
							<div class="mb-1 flex items-center justify-between">
								<span class="block text-xs text-base-500">{$i18n.t('Assistant Avatar')}</span>
								{#if meta.avatar_url}
									<button
										type="button"
										class="text-xs text-base-500 transition hover:text-base-700 dark:hover:text-base-200"
										disabled={loading || avatarBusy}
										on:click={() => (meta = { ...meta, avatar_url: null })}
									>
										{$i18n.t('Remove')}
									</button>
								{/if}
							</div>
							<div class="flex items-start gap-3">
								<div
									class="flex size-12 shrink-0 items-center justify-center overflow-hidden rounded-xl bg-base-50 text-base-500 dark:bg-base-850/40 dark:text-base-400"
								>
									{#if meta.avatar_url}
										<img
											src={meta.avatar_url}
											alt={$i18n.t('Assistant Avatar')}
											class="size-full object-cover"
										/>
									{:else if meta.icon}
										<Emoji shortCode={meta.icon} className="size-6" />
									{:else}
										<FolderIcon className="size-6" />
									{/if}
								</div>
								{#if canGenerateAvatar}
									<div class="flex min-w-0 flex-1 flex-col gap-1.5">
										<button
											type="button"
											class="flex w-fit items-center gap-1.5 rounded-lg bg-base-100/70 px-2.5 py-1 text-xs text-base-800 transition hover:bg-base-100 disabled:opacity-60 dark:bg-base-850 dark:text-base-100 dark:hover:bg-base-800"
											disabled={loading || avatarBusy}
											on:click={generateAvatar}
										>
											{#if avatarBusy}
												<Spinner className="size-3.5" />
												<span
													>{avatarExtracting
														? $i18n.t('Extracting prompt...')
														: $i18n.t('Generating...')}</span
												>
											{:else}
												<SparklesIcon className="size-3.5" />
												<span>
													{meta.avatar_url
														? $i18n.t('Regenerate Avatar')
														: $i18n.t('Generate Avatar')}
												</span>
											{/if}
										</button>
										<span class="text-[0.6875rem] leading-snug text-base-500">
											{$i18n.t(
												'Uses an LLM to turn the system prompt into a visual description, then generates the image from that description. Click Save to apply.'
											)}
										</span>
									</div>
								{/if}
							</div>
							{#if canGenerateAvatar}
								<div class="mt-2.5 grid grid-cols-1 gap-2 sm:grid-cols-2">
									<div>
										<label
											for="folder-avatar-llm-model"
											class="mb-1 block text-xs font-normal text-base-500"
										>
											{$i18n.t('Prompt Extraction Model')}
										</label>
										<select
											id="folder-avatar-llm-model"
											class="w-full rounded-lg bg-base-50 px-2 py-1.5 text-xs text-base-800 outline-hidden disabled:opacity-60 dark:bg-base-850 dark:text-base-100"
											bind:value={meta.avatar_llm_model}
											disabled={loading || avatarBusy}
										>
											<option value="">{$i18n.t('Default')}</option>
											{#each avatarLlmModelOptions as m (m.id)}
												<option value={m.id}>{m.name}</option>
											{/each}
											{#if meta.avatar_llm_model && !avatarLlmModelOptions.some((m) => m.id === meta.avatar_llm_model)}
												<option value={meta.avatar_llm_model}>
													{$i18n.t('Unavailable')}: {meta.avatar_llm_model}
												</option>
											{/if}
										</select>
									</div>
									<div>
										<label
											for="folder-avatar-image-model"
											class="mb-1 block text-xs font-normal text-base-500"
										>
											{$i18n.t('Image Generation Model')}
										</label>
										<select
											id="folder-avatar-image-model"
											class="w-full rounded-lg bg-base-50 px-2 py-1.5 text-xs text-base-800 outline-hidden disabled:opacity-60 dark:bg-base-850 dark:text-base-100"
											bind:value={meta.avatar_image_model}
											disabled={loading || avatarBusy}
										>
											<option value="">{$i18n.t('Default')}</option>
											{#each avatarImageModelOptions as item (item.value)}
												<option value={item.value}>{item.label}</option>
											{/each}
										</select>
									</div>
								</div>
								<div class="mt-2.5">
									<span class="mb-1 block text-xs font-normal text-base-500">
										{$i18n.t('Avatar Style')}
									</span>
									<div class="flex flex-wrap gap-1.5">
										{#each AVATAR_STYLE_OPTIONS as style (style.key)}
											<button
												type="button"
												class="rounded-full px-2.5 py-1 text-xs transition disabled:opacity-60 {meta.avatar_style ===
												style.key
													? 'bg-base-900 text-base-0 dark:bg-base-100 dark:text-base-900'
													: 'bg-base-50 text-base-600 hover:bg-base-100 dark:bg-base-850 dark:text-base-300 dark:hover:bg-base-800'}"
												disabled={loading || avatarBusy}
												on:click={() => (meta = { ...meta, avatar_style: style.key })}
											>
												{$i18n.t(style.labelKey)}
											</button>
										{/each}
									</div>
									{#if meta.avatar_style === 'custom'}
										<input
											type="text"
											class="mt-1.5 w-full rounded-lg bg-base-50 px-2.5 py-1.5 text-xs dark:bg-base-850 dark:text-base-200 placeholder:text-base-400 dark:placeholder:text-base-600 outline-hidden disabled:opacity-60"
											placeholder={$i18n.t(
												'Describe a custom art style, e.g. watercolor, cyberpunk neon, clay figurine...'
											)}
											aria-label={$i18n.t('Custom')}
											disabled={loading || avatarBusy}
											bind:value={meta.avatar_style_custom}
										/>
									{/if}
								</div>
								<div class="mt-2">
									<div class="mb-1 flex items-center justify-between">
										<label for="folder-avatar-prompt" class="text-xs font-normal text-base-500">
											{$i18n.t('Avatar Image Prompt')}
										</label>
										<button
											type="button"
											class="text-xs text-base-500 transition hover:text-base-700 disabled:opacity-60 dark:hover:text-base-200"
											disabled={loading || avatarBusy}
											on:click={extractAvatarPromptHandler}
										>
											{$i18n.t('Extract from system prompt')}
										</button>
									</div>
									<Textarea
										id="folder-avatar-prompt"
										ariaLabel={$i18n.t('Avatar Image Prompt')}
										rows={3}
										placeholder={$i18n.t(
											'Subject and appearance prompt; combined with the selected avatar style when generating. Leave blank to auto-extract from the system prompt.'
										)}
										className="w-full rounded-lg bg-base-50 px-2.5 py-1.5 text-xs dark:bg-base-850 dark:text-base-200 placeholder:text-base-400 dark:placeholder:text-base-600 outline-hidden disabled:opacity-60"
										disabled={loading || avatarBusy}
										bind:value={meta.avatar_prompt}
									/>
								</div>
							{/if}
						</div>
					{/if}

					<input
						id="folder-background-image-input"
						type="file"
						hidden
						accept="image/*"
						on:change={(e) => {
							const inputFiles = e.target.files;

							let reader = new FileReader();
							reader.onload = (event) => {
								let originalImageUrl = `${event.target.result}`;
								meta.background_image_url = originalImageUrl;
							};

							if (
								inputFiles &&
								inputFiles.length > 0 &&
								['image/gif', 'image/webp', 'image/jpeg', 'image/png'].includes(
									inputFiles[0]['type']
								)
							) {
								reader.readAsDataURL(inputFiles[0]);
							} else {
								console.log(`Unsupported File Type '${inputFiles[0]['type']}'.`);

								// clear the input
								e.target.value = '';
							}
						}}
					/>

					<div class="flex justify-between w-full mt-1 items-center">
						<div id="folder-background-image-label" class="text-xs text-base-500">
							{$i18n.t('Folder Background Image')}
						</div>

						<div class="">
							<button
								aria-labelledby="folder-background-image-label folder-background-image-state"
								class="p-1 px-3 text-xs flex rounded-sm transition"
								on:click={() => {
									if (meta?.background_image_url !== null) {
										meta.background_image_url = null;
									} else {
										const input = document.getElementById('folder-background-image-input');
										if (input) {
											input.click();
										}
									}
								}}
								type="button"
							>
								<span class="ms-2 self-center" id="folder-background-image-state"
									>{(meta?.background_image_url ?? null) === null
										? $i18n.t('Upload')
										: $i18n.t('Reset')}</span
								>
							</button>
						</div>
					</div>

					<hr class=" border-base-50 dark:border-base-850/30 my-2.5 w-full" />

					<Collapsible
						title={$i18n.t('Advanced')}
						bind:open={showAdvanced}
						buttonClassName="w-full py-1 text-xs font-normal text-base-600 hover:text-base-900 dark:text-base-400 dark:hover:text-base-100 transition"
					>
						<div slot="content" class="space-y-0.5 pt-1">
							<div
								class="grid min-h-7 grid-cols-[7rem_minmax(0,1fr)] items-center gap-2 px-1 text-xs font-normal text-base-600 dark:text-base-400 sm:grid-cols-[8rem_minmax(0,1fr)]"
							>
								<ModelSettingsLabel
									label={$i18n.t('Machine')}
									description={$i18n.t(
										'Chats, files and terminals in this folder run on this machine.'
									)}
								/>
								<div class="flex min-w-0">
									<MachineMenu
										selectedMachineId={folderMachineSelection}
										onSelect={folderMachineSelection.set}
										showDirectory={false}
									>
										{#snippet trigger(selected: string | null, label: string)}
											<button
												type="button"
												class="flex w-fit max-w-full min-w-0 items-center gap-1 bg-transparent px-0.5 text-start text-xs font-normal text-base-900 dark:text-base-100"
											>
												<span class="sr-only">{$i18n.t('Machine')}: </span>
												<span class="truncate">{selected ? label : $i18n.t('None')}</span>
												<ChevronDown className="size-3 shrink-0" />
											</button>
										{/snippet}
									</MachineMenu>
								</div>
							</div>
							{#if data.machine_id}
								<div
									class="grid grid-cols-[7rem_minmax(0,1fr)] items-start gap-2 px-1 py-1 sm:grid-cols-[8rem_minmax(0,1fr)]"
								>
									<label
										for="folder-working-directory"
										class="block text-xs font-normal text-base-600 dark:text-base-400"
									>
										<ModelSettingsLabel
											label={$i18n.t('Working directory')}
											description={$i18n.t(
												'Path on the selected machine. Chats, files and terminals in this folder start here.'
											)}
										/>
									</label>
									<div class="flex min-w-0 items-center gap-2">
										<input
											id="folder-working-directory"
											class="min-w-0 flex-1 bg-transparent text-xs font-normal text-base-900 outline-hidden placeholder:text-base-400 dark:text-base-100 dark:placeholder:text-base-600"
											bind:value={data.working_directory}
											placeholder={$i18n.t('Use the machine’s default directory')}
										/>
										<button
											type="button"
											aria-label={$i18n.t('Browse directories')}
											title={$i18n.t('Browse directories')}
											class="shrink-0 text-base-500 hover:text-base-900 dark:hover:text-base-100"
											on:click={() => (showDirectoryPicker = true)}
											><FolderOpen className="size-3.5" /></button
										>
									</div>
								</div>
							{/if}

							<div
								class="grid min-h-7 grid-cols-[7rem_minmax(0,1fr)] items-center gap-2 px-1 sm:grid-cols-[8rem_minmax(0,1fr)]"
							>
								<label
									for="model-selector-folder-default-button"
									class="shrink-0 text-xs font-normal text-base-600 dark:text-base-400"
								>
									<ModelSettingsLabel
										label={$i18n.t('Default Model')}
										description={$i18n.t(
											'Select the model used by default for new chats in this folder.'
										)}
									/>
								</label>
								<div class="flex min-w-0 items-center justify-between gap-2">
									<div class="min-w-0">
										<ModelSelector
											id="folder-default"
											placeholder={$i18n.t('Use default')}
											disabled={modelsLoading}
											items={folderModels.map((model) => ({
												value: model.id,
												label: model.name,
												model
											}))}
											triggerClassName="text-xs font-normal text-base-900 dark:text-base-100"
											placement="auto"
											align="start"
											selectionOnly
											value={data.model_ids[0] ?? ''}
											bind:values={data.model_ids}
										/>
									</div>
									{#if modelsLoading}<Spinner className="size-3" />{/if}
									{#if data.model_ids.length}
										<button
											type="button"
											aria-label={$i18n.t('Reset')}
											class="shrink-0 py-1 text-base-500 hover:text-base-700 dark:hover:text-base-200 px-0"
											on:click={() => (data.model_ids = [])}
										>
											<XMark className="size-3" />
										</button>
									{/if}
								</div>
							</div>

							<Knowledge bind:selectedItems={data.files}>
								<ModelSettingsLabel
									slot="label"
									label={$i18n.t('Knowledge')}
									description={$i18n.t(
										'Attach knowledge bases, notes, or files for chats in this folder.'
									)}
								/>
							</Knowledge>
						</div>
					</Collapsible>
				</form>
			</div>
		</div>

		<div
			class="flex shrink-0 justify-end gap-1.5 px-4 pt-3 pb-4 text-sm font-normal"
			class:hidden={selectedTab !== 'general'}
		>
			<button
				class="flex h-7 shrink-0 items-center justify-center gap-1.5 rounded-lg bg-base-900 px-2.5 text-xs font-normal text-base-0 transition hover:bg-base-1000 disabled:opacity-60 dark:bg-base-100 dark:text-base-900 dark:hover:bg-base-0 disabled:cursor-not-allowed"
				type="submit"
				form="folder-form"
				disabled={loading}
			>
				{$i18n.t('Save')}

				{#if loading}
					<div class="shrink-0">
						<Spinner className="size-3" />
					</div>
				{/if}
			</button>
		</div>
	</div>
</Modal>

{#if show && edit && folder && ($user?.role === 'admin' || folder.user_id === $user?.id)}
	<FolderShareModal bind:show={showAccessModal} {folder} />
{/if}

{#if show && showDirectoryPicker && data.machine_id}
	<Modal bind:show={showDirectoryPicker} ariaLabel={$i18n.t('Choose working directory')} size="md">
		<div class="px-2 py-4">
			<div class="mb-3 flex items-center justify-between px-2 text-sm">
				<span>{$i18n.t('Choose working directory')}</span>
				<button
					type="button"
					aria-label={$i18n.t('Close')}
					class="text-base-500 hover:text-base-900 dark:hover:text-base-100"
					on:click={() => (showDirectoryPicker = false)}><XMark className="size-4" /></button
				>
			</div>
			<div class="h-[60dvh] min-h-0">
				{#await import('$lib/components/chat/FileNav.svelte') then { default: FileNav }}
					<FileNav
						machineId={data.machine_id}
						initialDirectory={data.working_directory || null}
						manageFileRequests={false}
						showTerminalDock={false}
						onSelectDirectory={(path) => {
							data.working_directory = path;
							showDirectoryPicker = false;
						}}
					/>
				{/await}
			</div>
		</div>
	</Modal>
{/if}
