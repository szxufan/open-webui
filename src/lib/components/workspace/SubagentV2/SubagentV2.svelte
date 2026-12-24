<script lang="ts">
	import { onMount } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { getAccessToken } from '$lib/stores/session';
	import { models as modelsStore, user } from '$lib/stores';
	import { getModels } from '$lib/apis';
	import { getFolders } from '$lib/apis/folders';
	import Emoji from '$lib/components/common/Emoji.svelte';
	import PageTitle from '$lib/components/common/PageTitle.svelte';
	import {
		getSubagents,
		createSubagent,
		updateSubagent,
		deleteSubagent,
		type SubagentDefinition,
		type SubagentForm as SubagentFormPayload
	} from '$lib/apis/subagent-v2';
	import SubagentForm from './SubagentForm.svelte';
	import SubagentSessions from './SubagentSessions.svelte';

	let loading = true;
	let loadError = '';
	let folderLoadError = '';
	let agents: SubagentDefinition[] = [];
	let allFolders: any[] = [];
	let modelList: any[] = [];

	let activeTab: 'agents' | 'sessions' = 'agents';
	let sessionAgentId = '';

	let showForm = false;
	let editingAgent: SubagentDefinition | null = null;
	let saving = false;

	let deletingAgent: SubagentDefinition | null = null;
	let deleting = false;

	$: canView = $user?.role === 'admin' || ($user?.permissions?.features?.subagents ?? true);
	$: myFolders = allFolders.filter((folder) => !folder.user_id || folder.user_id === $user?.id);
	$: folderMap = Object.fromEntries(myFolders.map((f) => [f.id, f]));

	onMount(() => {
		loadAll();
	});

	const errorDetail = (err: any): string => {
		if (typeof err === 'string' && err.trim()) return err;
		if (typeof err?.detail === 'string' && err.detail) return err.detail;
		if (err?.detail !== undefined && err?.detail !== null) return JSON.stringify(err.detail);
		return err?.message || '未知错误';
	};

	const loadAll = async () => {
		loading = true;
		loadError = '';
		folderLoadError = '';
		try {
			const token = getAccessToken();
			const [agentResult, folderResult] = await Promise.allSettled([
				getSubagents(token),
				getFolders(token)
			]);

			if (agentResult.status === 'fulfilled') {
				agents = agentResult.value;
			} else {
				loadError = `加载协作子代理失败：${errorDetail(agentResult.reason)}`;
			}

			if (folderResult.status === 'fulfilled' && Array.isArray(folderResult.value)) {
				allFolders = folderResult.value;
			} else {
				allFolders = [];
				folderLoadError =
					folderResult.status === 'rejected'
						? errorDetail(folderResult.reason)
						: 'Folder 接口返回了非数组数据';
			}

			if ($modelsStore && $modelsStore.length > 0) {
				modelList = $modelsStore;
			} else {
				modelList = await getModels(token).catch(() => []);
			}
		} finally {
			loading = false;
		}
	};

	const startCreate = () => {
		editingAgent = null;
		showForm = true;
	};

	const startEdit = (agent: SubagentDefinition) => {
		editingAgent = agent;
		showForm = true;
	};

	const handleSave = async (event: CustomEvent<SubagentFormPayload>) => {
		if (saving) return;
		if (folderLoadError) {
			toast.error(`Folder 列表加载失败，无法保存子代理：${folderLoadError}`);
			return;
		}
		saving = true;
		const token = getAccessToken();
		try {
			if (editingAgent) {
				await updateSubagent(token, editingAgent.id, event.detail);
				toast.success('子代理已更新');
			} else {
				await createSubagent(token, event.detail);
				toast.success('子代理已创建');
			}
			showForm = false;
			editingAgent = null;
			await loadAll();
		} catch (err: any) {
			toast.error(err?.message || '保存失败');
		} finally {
			saving = false;
		}
	};

	const confirmDelete = async () => {
		if (!deletingAgent || deleting) return;
		const deletedId = deletingAgent.id;
		deleting = true;
		try {
			await deleteSubagent(getAccessToken(), deletedId);
			agents = agents.filter((a) => a.id !== deletedId);
			if (sessionAgentId === deletedId) {
				sessionAgentId = '';
			}
			toast.success('子代理已删除');
			deletingAgent = null;
		} catch (err: any) {
			toast.error(err?.message || '删除失败');
		} finally {
			deleting = false;
		}
	};

	const viewSessions = (agent: SubagentDefinition) => {
		sessionAgentId = agent.id;
		activeTab = 'sessions';
	};

	const groupAllows = (fromFolderId: string, toFolderId: string) =>
		agents.some(
			(agent) =>
				agent.folder_id === fromFolderId && (agent.allowed_folder_ids ?? []).includes(toFolderId)
		);

	const getTargets = (agent: SubagentDefinition) => {
		return (agent.allowed_folder_ids ?? []).map((sourceId) => ({
			id: sourceId,
			name: folderMap[sourceId]?.name ?? sourceId,
			bidirectional:
				groupAllows(agent.folder_id, sourceId) && groupAllows(sourceId, agent.folder_id)
		}));
	};

	const getModelName = (modelId: string) => {
		const found = modelList.find((m) => m.id === modelId);
		return found?.name && found.name !== modelId ? `${found.name}（${modelId}）` : modelId;
	};
</script>

<PageTitle title="协作子代理" />

{#if !canView}
	<div class="py-16 text-center text-sm text-base-500 dark:text-base-400">
		你没有查看协作子代理的权限。
	</div>
{:else}
	<div class="max-w-5xl mx-auto py-4 px-1 space-y-4">
		<div class="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
			<div>
				<h1 class="text-lg font-semibold text-base-900 dark:text-base-100">协作子代理</h1>
				<p class="text-xs text-base-500 dark:text-base-400 mt-0.5">
					管理供 AI 自主调用的子代理定义与查看执行记录。子代理仅由 AI
					调用，不支持手动新建会话或发起协作。
				</p>
			</div>
			{#if activeTab === 'agents'}
				<button
					type="button"
					on:click={() => (showForm ? (showForm = false) : startCreate())}
					class="self-start sm:self-auto px-3.5 py-1.5 rounded-xl text-sm bg-base-900 text-base-0 hover:bg-base-800 dark:bg-base-100 dark:text-base-900 dark:hover:bg-base-200 transition shrink-0"
				>
					{showForm ? '收起表单' : '+ 新建子代理定义'}
				</button>
			{/if}
		</div>

		<div class="flex items-center gap-4 border-b border-base-200 dark:border-base-800 text-sm">
			<button
				type="button"
				on:click={() => (activeTab = 'agents')}
				class="pb-2 -mb-px border-b-2 transition {activeTab === 'agents'
					? 'border-base-900 dark:border-base-100 text-base-900 dark:text-base-100 font-medium'
					: 'border-transparent text-base-500 hover:text-base-800 dark:hover:text-base-200'}"
			>
				代理定义（{agents.length}）
			</button>
			<button
				type="button"
				on:click={() => (activeTab = 'sessions')}
				class="pb-2 -mb-px border-b-2 transition {activeTab === 'sessions'
					? 'border-base-900 dark:border-base-100 text-base-900 dark:text-base-100 font-medium'
					: 'border-transparent text-base-500 hover:text-base-800 dark:hover:text-base-200'}"
			>
				执行记录
			</button>
		</div>

		{#if folderLoadError}
			<div
				class="rounded-2xl bg-red-50 dark:bg-red-950/30 border border-red-200 dark:border-red-900 px-4 py-3 text-sm text-red-600 dark:text-red-400 flex items-start justify-between gap-3"
			>
				<div class="space-y-1">
					<div class="font-medium">Folder 功能未启用或无权限，或 Folder 列表加载失败</div>
					<div class="text-xs break-words">错误详情：{folderLoadError}</div>
					<div class="text-xs">
						在 Folder 恢复正常前，创建和编辑子代理表单的保存已被禁用（表单中的所属 Folder
						可能因此显示为不可用）。
					</div>
				</div>
				<button type="button" class="underline shrink-0" on:click={loadAll} disabled={loading}
					>重试</button
				>
			</div>
		{/if}

		{#if activeTab === 'agents'}
			{#if showForm}
				{#key editingAgent ? editingAgent.id : 'new'}
					<SubagentForm
						initialData={editingAgent}
						folders={myFolders}
						models={modelList}
						{saving}
						{folderLoadError}
						on:save={handleSave}
						on:cancel={() => {
							showForm = false;
							editingAgent = null;
						}}
					/>
				{/key}
			{/if}

			{#if loadError}
				<div
					class="rounded-2xl bg-red-50 dark:bg-red-950/30 border border-red-200 dark:border-red-900 px-4 py-3 text-sm text-red-600 dark:text-red-400 flex items-center justify-between"
				>
					<span>{loadError}</span>
					<button type="button" class="underline shrink-0" on:click={loadAll}>重试</button>
				</div>
			{/if}

			{#if loading}
				<div
					class="rounded-2xl border border-base-200 dark:border-base-800 py-16 text-center text-sm text-base-500 dark:text-base-400"
				>
					加载子代理列表中…
				</div>
			{:else if agents.length === 0}
				<div
					class="rounded-2xl border border-dashed border-base-300 dark:border-base-700 py-16 text-center"
				>
					<div class="text-sm text-base-700 dark:text-base-300">还没有协作子代理定义</div>
					<p class="text-xs text-base-500 dark:text-base-400 mt-1.5">
						创建一个子代理定义后，AI 即可根据描述委派任务；子代理不会在对话之外自动运行。
					</p>
				</div>
			{:else}
				<div class="grid grid-cols-1 gap-3">
					{#each agents as agent (agent.id)}
						{@const targets = getTargets(agent)}
						{@const biCount = targets.filter((t) => t.bidirectional).length}
						<div
							class="rounded-2xl border border-base-200 dark:border-base-800 bg-base-0 dark:bg-base-900 p-4"
						>
							<div class="flex items-start justify-between gap-3">
								<div class="min-w-0 flex-1">
									<div class="flex flex-wrap items-center gap-2">
										{#if agent.folder_icon}
											{#if /^(https?:\/\/|data:image\/|\/)/.test(agent.folder_icon)}
												<img src={agent.folder_icon} alt="" class="size-4 rounded object-cover" />
											{:else}
												<Emoji shortCode={agent.folder_icon} className="size-4" />
											{/if}
										{/if}
										<h3 class="font-semibold text-sm text-base-900 dark:text-base-100">
											{agent.name}
										</h3>
										<span
											class="px-2 py-0.5 rounded-full text-xs bg-base-100 dark:bg-base-800 text-base-600 dark:text-base-300"
										>
											{folderMap[agent.folder_id]?.name ?? agent.folder_name ?? agent.folder_id}
										</span>
									</div>
									{#if agent.description}
										<p class="mt-1.5 text-xs text-base-600 dark:text-base-400 whitespace-pre-wrap">
											{agent.description}
										</p>
									{/if}
									<p class="mt-1.5 text-xs text-base-500 dark:text-base-400 truncate">
										模型：{getModelName(agent.model_id)}
									</p>
									<p class="mt-1 text-xs text-base-500 dark:text-base-400">
										功能：{[
											agent.web_search_enabled ? '联网' : '',
											agent.image_generation_enabled ? '图片' : '',
											agent.video_generation_enabled ? '视频' : '',
											agent.code_interpreter_enabled ? '代码' : ''
										]
											.filter(Boolean)
											.join(' / ') || '未开启专属功能'}
									</p>
								</div>

								<div class="flex items-center gap-1.5 shrink-0">
									<button
										type="button"
										on:click={() => viewSessions(agent)}
										class="px-2.5 py-1 rounded-lg text-xs bg-base-100 hover:bg-base-200 dark:bg-base-850 dark:hover:bg-base-800 transition"
									>
										执行记录
									</button>
									<button
										type="button"
										on:click={() => startEdit(agent)}
										class="px-2.5 py-1 rounded-lg text-xs bg-base-100 hover:bg-base-200 dark:bg-base-850 dark:hover:bg-base-800 transition"
									>
										编辑
									</button>
									<button
										type="button"
										on:click={() => (deletingAgent = agent)}
										class="px-2.5 py-1 rounded-lg text-xs text-red-600 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-950/30 transition"
									>
										删除
									</button>
								</div>
							</div>

							<div class="mt-3 pt-3 border-t border-base-100 dark:border-base-850">
								<div class="text-xs text-base-500 dark:text-base-400 mb-1.5">
									允许来源 Folder 调用：{targets.length} 个（其中双向 {biCount} 个 · 仅入站 {targets.length -
										biCount} 个）
								</div>
								{#if targets.length === 0}
									<div class="text-xs text-base-500 dark:text-base-400">
										尚未授权任何来源 Folder 中的 AI 调用。
									</div>
								{:else}
									<div class="flex flex-wrap gap-1.5">
										{#each targets as target (target.id)}
											<span
												class="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-lg text-xs bg-base-50 dark:bg-base-850 border border-base-200 dark:border-base-800"
											>
												<span class="text-base-800 dark:text-base-200">{target.name}</span>
												<span
													class="text-[11px] {target.bidirectional
														? 'text-emerald-600 dark:text-emerald-400'
														: 'text-base-400 dark:text-base-500'}"
												>
													{target.bidirectional ? '双向' : '仅允许它调用我'}
												</span>
											</span>
										{/each}
									</div>
								{/if}
							</div>
						</div>
					{/each}
				</div>
			{/if}
		{:else}
			<SubagentSessions bind:selectedAgentId={sessionAgentId} {agents} folders={myFolders} />
		{/if}
	</div>

	{#if deletingAgent}
		<div
			class="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4"
			role="dialog"
			aria-modal="true"
		>
			<div
				class="w-full max-w-sm rounded-2xl bg-base-0 dark:bg-base-900 border border-base-200 dark:border-base-800 p-5 shadow-xl"
			>
				<h3 class="text-sm font-semibold text-base-900 dark:text-base-100">删除子代理定义</h3>
				<p class="mt-2 text-xs text-base-600 dark:text-base-400">
					确定删除「{deletingAgent.name}」吗？删除后 AI 将无法再调用该子代理，已有执行记录不受影响。
				</p>
				<div class="mt-5 flex items-center justify-end gap-2">
					<button
						type="button"
						disabled={deleting}
						on:click={() => (deletingAgent = null)}
						class="px-3.5 py-1.5 rounded-xl text-sm bg-base-100 hover:bg-base-200 dark:bg-base-850 dark:hover:bg-base-800 disabled:opacity-50 transition"
					>
						取消
					</button>
					<button
						type="button"
						disabled={deleting}
						on:click={confirmDelete}
						class="px-3.5 py-1.5 rounded-xl text-sm bg-red-600 text-white hover:bg-red-700 disabled:opacity-50 transition"
					>
						{deleting ? '删除中…' : '确认删除'}
					</button>
				</div>
			</div>
		</div>
	{/if}
{/if}
