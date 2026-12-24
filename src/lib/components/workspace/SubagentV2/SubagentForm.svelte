<script lang="ts">
	import { createEventDispatcher } from 'svelte';
	import { toast } from 'svelte-sonner';
	import Switch from '$lib/components/common/Switch.svelte';
	import { getAccessToken } from '$lib/stores/session';
	import { getFolderById } from '$lib/apis/folders';
	import type {
		SubagentDefinition,
		SubagentForm as SubagentFormPayload
	} from '$lib/apis/subagent-v2';

	export let initialData: SubagentDefinition | null = null;
	export let folders: any[] = [];
	export let models: any[] = [];
	export let saving = false;
	export let folderLoadError = '';

	const dispatch = createEventDispatcher<{
		save: SubagentFormPayload;
		cancel: void;
	}>();

	let name = initialData?.name ?? '';
	let description = initialData?.description ?? '';
	let model_id = initialData?.model_id ?? '';
	let folder_id = initialData?.folder_id ?? '';
	let allowed_folder_ids: string[] = [...(initialData?.allowed_folder_ids ?? [])];
	let web_search_enabled = initialData?.web_search_enabled ?? false;
	let image_generation_enabled = initialData?.image_generation_enabled ?? false;
	let video_generation_enabled = initialData?.video_generation_enabled ?? false;
	let code_interpreter_enabled = initialData?.code_interpreter_enabled ?? false;
	let validationError = '';

	let systemPrompt = initialData?.system_prompt ?? '';
	let systemPromptFolderId = '';
	let systemPromptLoading = false;
	let systemPromptError = '';
	let systemPromptRequestSeq = 0;
	let lastPromptRequestFolderId: string | null = null;

	$: selectedFolder = folders.find((f) => f.id === folder_id) ?? null;
	$: selectableFolders = folders;
	$: invalidAllowedFolderIds = allowed_folder_ids.filter(
		(id) => !folders.some((folder) => folder.id === id)
	);
	$: handleFolderIdChange(folder_id);

	function handleFolderIdChange(id: string) {
		if (id === lastPromptRequestFolderId) return;
		lastPromptRequestFolderId = id;
		if (!id) {
			systemPromptRequestSeq += 1;
			systemPrompt = '';
			systemPromptFolderId = '';
			systemPromptLoading = false;
			systemPromptError = '';
			return;
		}
		loadSystemPrompt(id);
	}

	const errorDetail = (err: any): string => {
		if (typeof err === 'string' && err.trim()) return err;
		if (typeof err?.detail === 'string' && err.detail) return err.detail;
		if (err?.detail !== undefined && err?.detail !== null) return JSON.stringify(err.detail);
		return err?.message || '未知错误';
	};

	async function loadSystemPrompt(id: string) {
		const seq = ++systemPromptRequestSeq;
		systemPromptLoading = true;
		systemPromptError = '';
		try {
			const folder = await getFolderById(getAccessToken(), id);
			if (seq !== systemPromptRequestSeq) return;
			if (!folder) throw new Error('未获取到该 Folder 的信息');
			systemPrompt = folder?.data?.system_prompt ?? '';
			systemPromptFolderId = id;
			systemPromptError = '';
		} catch (err: any) {
			if (seq !== systemPromptRequestSeq) return;
			systemPrompt = '';
			systemPromptFolderId = '';
			systemPromptError = errorDetail(err);
		} finally {
			if (seq === systemPromptRequestSeq) systemPromptLoading = false;
		}
	}

	const modelLabel = (m: any) => {
		const id = String(m?.id ?? '');
		const label = m?.name ? String(m.name) : id;
		return label && label !== id ? `${label}（${id}）` : id || label;
	};

	const toggleAllowed = (id: string) => {
		if (allowed_folder_ids.includes(id)) {
			allowed_folder_ids = allowed_folder_ids.filter((item) => item !== id);
		} else {
			allowed_folder_ids = [...allowed_folder_ids, id];
		}
	};

	const removeAllowedFolder = (id: string) => {
		allowed_folder_ids = allowed_folder_ids.filter((item) => item !== id);
	};

	const submit = () => {
		validationError = '';
		if (folderLoadError) {
			validationError = `Folder 列表加载失败，暂时无法保存：${folderLoadError}`;
			return;
		}
		if (!name.trim()) {
			validationError = '请填写子代理名称。';
			return;
		}
		if (!model_id) {
			validationError = '请选择模型。';
			return;
		}
		if (!folder_id) {
			validationError = '请选择所属 Folder。';
			return;
		}
		if (!selectedFolder) {
			validationError = `所属 Folder（${folder_id}）不存在、已删除或当前无权限访问，请重新选择所属 Folder 后再保存。`;
			return;
		}
		if (systemPromptError) {
			validationError = `当前所属 Folder 的系统提示词加载失败（${systemPromptError}），请重试加载或更换所属 Folder 后再保存。`;
			return;
		}
		if (systemPromptLoading || systemPromptFolderId !== folder_id) {
			validationError = '系统提示词正在加载，请稍候待加载完成后再保存。';
			return;
		}

		const validAllowedFolderIds = allowed_folder_ids.filter((id) =>
			folders.some((folder) => folder.id === id)
		);
		const removedCount = allowed_folder_ids.length - validAllowedFolderIds.length;
		if (removedCount > 0) {
			allowed_folder_ids = validAllowedFolderIds;
			toast.info(`已自动剔除 ${removedCount} 个已失效/已删除的授权 Folder`);
		}

		dispatch('save', {
			name: name.trim(),
			description: description.trim(),
			model_id,
			folder_id,
			allowed_folder_ids: validAllowedFolderIds,
			web_search_enabled,
			image_generation_enabled,
			video_generation_enabled,
			code_interpreter_enabled
		});
	};
</script>

<div
	class="rounded-2xl border border-base-200 dark:border-base-800 p-4 md:p-5 bg-base-0 dark:bg-base-900"
>
	<div class="flex items-center justify-between mb-4">
		<h2 class="text-base font-semibold text-base-900 dark:text-base-100">
			{initialData ? '编辑协作子代理' : '新建协作子代理'}
		</h2>
		<span class="text-xs text-base-500 dark:text-base-400">仅供 AI 调用，不用于手动发起会话</span>
	</div>

	{#if folderLoadError}
		<div
			class="mb-4 rounded-xl bg-red-50 dark:bg-red-950/30 border border-red-200 dark:border-red-900 px-3 py-2 text-sm text-red-600 dark:text-red-400"
		>
			Folder 功能未启用或无权限，或 Folder 列表加载失败：{folderLoadError}。请恢复 Folder
			访问后重试，当前不可保存。
		</div>
	{/if}

	{#if validationError}
		<div
			class="mb-4 rounded-xl bg-red-50 dark:bg-red-950/30 border border-red-200 dark:border-red-900 px-3 py-2 text-sm text-red-600 dark:text-red-400"
		>
			{validationError}
		</div>
	{/if}

	<form class="space-y-4" on:submit|preventDefault={submit}>
		<div class="grid grid-cols-1 md:grid-cols-2 gap-4">
			<label class="block">
				<span class="block text-xs font-medium mb-1 text-base-700 dark:text-base-300">名称 *</span>
				<input
					type="text"
					bind:value={name}
					placeholder="例如：代码审查助手"
					maxlength="100"
					class="w-full rounded-xl bg-base-50 dark:bg-base-850 border border-base-200 dark:border-base-800 px-3 py-2 text-sm outline-none focus:border-base-400 dark:focus:border-base-600"
				/>
			</label>

			<label class="block">
				<span class="block text-xs font-medium mb-1 text-base-700 dark:text-base-300">模型 *</span>
				<select
					bind:value={model_id}
					class="w-full rounded-xl bg-base-50 dark:bg-base-850 border border-base-200 dark:border-base-800 px-3 py-2 text-sm outline-none focus:border-base-400 dark:focus:border-base-600"
				>
					<option value="" disabled>请选择模型</option>
					{#if model_id && !models.some((m) => m.id === model_id)}
						<option value={model_id}>{model_id}</option>
					{/if}
					{#each models as model (model.id)}
						<option value={model.id}>{modelLabel(model)}</option>
					{/each}
				</select>
			</label>
		</div>

		<label class="block">
			<span class="block text-xs font-medium mb-1 text-base-700 dark:text-base-300">描述</span>
			<textarea
				bind:value={description}
				rows="2"
				placeholder="简要说明该子代理的职责，供 AI 判断何时委派任务"
				class="w-full rounded-xl bg-base-50 dark:bg-base-850 border border-base-200 dark:border-base-800 px-3 py-2 text-sm outline-none focus:border-base-400 dark:focus:border-base-600"
			></textarea>
		</label>

		<div>
			<label class="block">
				<span class="block text-xs font-medium mb-1 text-base-700 dark:text-base-300"
					>所属 Folder（系统提示词与会话保存分组）*</span
				>

				<select
					bind:value={folder_id}
					class="w-full rounded-xl bg-base-50 dark:bg-base-850 border border-base-200 dark:border-base-800 px-3 py-2 text-sm outline-none focus:border-base-400 dark:focus:border-base-600"
				>
					<option value="" disabled>请选择 Folder</option>
					{#if folder_id && !folders.some((f) => f.id === folder_id)}
						<option value={folder_id}>
							{initialData?.folder_name ?? folder_id}（已失效/已删除）
						</option>
					{/if}
					{#each folders as folder (folder.id)}
						<option value={folder.id}>{folder.name}</option>
					{/each}
				</select>
			</label>
			{#if folder_id && !selectedFolder}
				<p class="mt-1.5 text-xs text-red-600 dark:text-red-400">
					当前所属 Folder（{folder_id}）不在可用 Folder 列表中，保存将被阻止。请重新选择有效的所属
					Folder（{folderLoadError
						? 'Folder 列表加载失败后也可能出现此提示'
						: '可能已删除或无权限'}）。
				</p>
			{/if}
			<p class="mt-1.5 text-xs text-base-500 dark:text-base-400">
				系统提示词由 Folder 提供（只读），子代理的提示词与保存路径均来自该 Folder。
			</p>

			{#if folder_id}
				<div class="mt-2 grid grid-cols-1 md:grid-cols-2 gap-3">
					<div>
						<div class="text-xs font-medium mb-1 text-base-600 dark:text-base-400">
							系统提示词预览（只读，来自 Folder）
						</div>
						<textarea
							readonly
							value={systemPromptLoading
								? '加载中…'
								: systemPromptError
									? `系统提示词加载失败：${systemPromptError}`
									: systemPromptFolderId === folder_id
										? systemPrompt || '（该 Folder 未设置系统提示词）'
										: '加载中…'}
							rows="4"
							class="w-full rounded-xl bg-base-100 dark:bg-base-850 border border-base-200 dark:border-base-800 px-3 py-2 text-xs font-mono text-base-600 dark:text-base-300 outline-none resize-y"
						></textarea>
						{#if systemPromptError && !systemPromptLoading}
							<div
								class="mt-1.5 flex items-start justify-between gap-2 text-xs text-red-600 dark:text-red-400"
							>
								<span>系统提示词加载失败：{systemPromptError}</span>
								<button
									type="button"
									class="underline shrink-0"
									on:click={() => loadSystemPrompt(folder_id)}>重试</button
								>
							</div>
						{/if}
					</div>
					<div>
						<div class="text-xs font-medium mb-1 text-base-600 dark:text-base-400">
							保存路径（来自 Folder）
						</div>
						<div
							class="rounded-xl bg-base-100 dark:bg-base-850 border border-base-200 dark:border-base-800 px-3 py-2 text-xs font-mono break-all text-base-600 dark:text-base-300 min-h-[2.25rem]"
						>
							{selectedFolder
								? `${selectedFolder.name}（Folder ID：${selectedFolder.id}）`
								: '所属 Folder 不可用，无法确定保存路径'}
						</div>
					</div>
				</div>
			{/if}
		</div>

		<div>
			<div class="mb-2">
				<div class="text-xs font-medium text-base-700 dark:text-base-300">子代理专属功能</div>
				<p class="mt-1 text-xs text-base-500 dark:text-base-400">
					开启后由子代理调用对应工具；系统全局功能开关、模型访问权限和外部服务配置仍然生效。
				</p>
			</div>
			<div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
				<div
					class="flex items-center justify-between rounded-xl border border-base-200 dark:border-base-800 p-3"
				>
					<div>
						<div class="text-sm font-medium text-base-800 dark:text-base-200">联网搜索</div>
						<div class="text-xs text-base-500 dark:text-base-400">允许子代理搜索网页</div>
					</div>
					<Switch bind:state={web_search_enabled} />
				</div>
				<div
					class="flex items-center justify-between rounded-xl border border-base-200 dark:border-base-800 p-3"
				>
					<div>
						<div class="text-sm font-medium text-base-800 dark:text-base-200">图片生成</div>
						<div class="text-xs text-base-500 dark:text-base-400">允许子代理生成或编辑图片</div>
					</div>
					<Switch bind:state={image_generation_enabled} />
				</div>
				<div
					class="flex items-center justify-between rounded-xl border border-base-200 dark:border-base-800 p-3"
				>
					<div>
						<div class="text-sm font-medium text-base-800 dark:text-base-200">视频生成</div>
						<div class="text-xs text-base-500 dark:text-base-400">允许子代理生成视频</div>
					</div>
					<Switch bind:state={video_generation_enabled} />
				</div>
				<div
					class="flex items-center justify-between rounded-xl border border-base-200 dark:border-base-800 p-3"
				>
					<div>
						<div class="text-sm font-medium text-base-800 dark:text-base-200">代码解释器</div>
						<div class="text-xs text-base-500 dark:text-base-400">
							允许运行代码；Jupyter 可后台执行，Pyodide 需源会话浏览器在线
						</div>
					</div>
					<Switch bind:state={code_interpreter_enabled} />
				</div>
			</div>
		</div>

		<div>
			<div class="flex items-center justify-between mb-1.5">
				<span class="text-xs font-medium text-base-700 dark:text-base-300"
					>允许以下 Folder 中的 AI 调用本子代理</span
				>
				<span class="text-xs text-base-500 dark:text-base-400"
					>已选 {allowed_folder_ids.length} 个</span
				>
			</div>
			{#if selectableFolders.length === 0}
				<div
					class="rounded-xl border border-dashed border-base-300 dark:border-base-700 px-3 py-3 text-xs text-base-500 dark:text-base-400"
				>
					{folder_id ? '没有其他可选的 Folder。' : '请先选择所属 Folder。'}
				</div>
			{:else}
				<div
					class="max-h-44 overflow-y-auto rounded-xl border border-base-200 dark:border-base-800 divide-y divide-base-100 dark:divide-base-850"
				>
					{#each selectableFolders as folder (folder.id)}
						<label
							class="flex items-center gap-2.5 px-3 py-2 cursor-pointer hover:bg-base-50 dark:hover:bg-base-850 text-sm"
						>
							<input
								type="checkbox"
								checked={allowed_folder_ids.includes(folder.id)}
								on:change={() => toggleAllowed(folder.id)}
								class="rounded border-base-300 dark:border-base-600"
							/>
							<span class="text-base-800 dark:text-base-200">{folder.name}</span>
						</label>
					{/each}
				</div>
			{/if}

			{#if invalidAllowedFolderIds.length > 0}
				<div
					class="mt-3 rounded-xl border border-amber-200 dark:border-amber-900/60 bg-amber-50/60 dark:bg-amber-950/20 p-3 space-y-2"
				>
					<div class="text-xs text-amber-700 dark:text-amber-400">
						以下授权 Folder 已失效/已删除（不在当前可用 Folder
						列表中）。可逐项移除；若未手动移除，保存时会自动剔除：
					</div>
					<div class="flex flex-wrap gap-2">
						{#each invalidAllowedFolderIds as invalidId (invalidId)}
							<span
								class="inline-flex items-center gap-2 rounded-lg bg-base-0 dark:bg-base-900 border border-base-200 dark:border-base-800 px-2.5 py-1 text-xs"
							>
								<span class="text-base-700 dark:text-base-200 font-mono">{invalidId}</span>
								<span
									class="rounded-full bg-amber-100 dark:bg-amber-950 px-1.5 py-0.5 text-[11px] text-amber-700 dark:text-amber-400"
								>
									已失效/已删除
								</span>
								<button
									type="button"
									class="text-red-600 hover:underline dark:text-red-400"
									on:click={() => removeAllowedFolder(invalidId)}
								>
									移除
								</button>
							</span>
						{/each}
					</div>
				</div>
			{/if}
		</div>

		<div class="flex items-center justify-end gap-2 pt-1">
			<button
				type="button"
				disabled={saving}
				on:click={() => dispatch('cancel')}
				class="px-3.5 py-1.5 rounded-xl text-sm bg-base-100 hover:bg-base-200 dark:bg-base-850 dark:hover:bg-base-800 text-base-700 dark:text-base-200 disabled:opacity-50 transition"
			>
				取消
			</button>
			<button
				type="submit"
				disabled={saving || Boolean(folderLoadError)}
				title={folderLoadError ? `Folder 列表加载失败，无法保存：${folderLoadError}` : undefined}
				class="px-3.5 py-1.5 rounded-xl text-sm bg-base-900 text-base-0 hover:bg-base-800 dark:bg-base-100 dark:text-base-900 dark:hover:bg-base-200 disabled:opacity-50 transition inline-flex items-center gap-2"
			>
				{#if saving}
					<span
						class="size-3.5 rounded-full border-2 border-current border-t-transparent animate-spin"
					></span>
					保存中…
				{:else}
					保存
				{/if}
			</button>
		</div>
	</form>
</div>
