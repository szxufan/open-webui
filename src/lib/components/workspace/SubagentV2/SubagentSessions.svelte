<script lang="ts">
	import { getAccessToken } from '$lib/stores/session';
	import {
		getSubagentSessions,
		type SubagentDefinition,
		type SubagentSession
	} from '$lib/apis/subagent-v2';

	export let agents: SubagentDefinition[] = [];
	export let folders: any[] = [];
	export let selectedAgentId = '';

	let sessions: SubagentSession[] = [];
	let loading = false;
	let error = '';
	let loadedKey: string | null = null;
	let requestSeq = 0;

	$: currentKey = selectedAgentId;
	$: if (currentKey !== loadedKey) {
		loadedKey = currentKey;
		loadSessions();
	}

	const errorDetail = (err: any): string => {
		if (typeof err === 'string' && err.trim()) return err;
		if (typeof err?.detail === 'string' && err.detail) return err.detail;
		if (err?.detail !== undefined && err?.detail !== null) return JSON.stringify(err.detail);
		return err?.message || '未知错误';
	};

	const loadSessions = async () => {
		const seq = ++requestSeq;
		const targetAgentId = selectedAgentId;
		loading = true;
		error = '';
		try {
			const token = getAccessToken();
			const results = await getSubagentSessions(token, targetAgentId || undefined);
			if (seq !== requestSeq) return;
			sessions = [...results].sort((a, b) => toMillis(b.updated_at) - toMillis(a.updated_at));
		} catch (err: any) {
			if (seq !== requestSeq) return;
			sessions = [];
			error = `加载执行记录失败：${errorDetail(err)}`;
		} finally {
			if (seq === requestSeq) loading = false;
		}
	};

	const folderName = (id?: string | null, fallback?: string | null) => {
		if (!id) return fallback || '—';
		return folders.find((f) => f.id === id)?.name ?? fallback ?? id;
	};

	function toMillis(ts?: number | string | null): number {
		if (!ts) return 0;
		if (typeof ts === 'string') {
			const parsed = Date.parse(ts);
			return Number.isNaN(parsed) ? 0 : parsed;
		}
		if (ts < 1e11) return ts * 1000;
		if (ts > 1e14) return ts / 1_000_000;
		return ts;
	}

	const formatTime = (ts?: number | string | null) => {
		const ms = toMillis(ts);
		if (!ms) return '—';
		return new Date(ms).toLocaleString('zh-CN', {
			month: '2-digit',
			day: '2-digit',
			hour: '2-digit',
			minute: '2-digit'
		});
	};

	const statusLabel = (status?: string | null) => {
		const map: Record<string, string> = {
			completed: '已完成',
			success: '成功',
			succeeded: '成功',
			running: '运行中',
			in_progress: '进行中',
			active: '进行中',
			waiting: '等待审批',
			pending: '等待中',
			queued: '排队中',
			failed: '失败',
			error: '错误',
			cancelled: '已取消',
			stopped: '已停止'
		};
		return (status && map[status.toLowerCase()]) || status || '未知';
	};

	const statusClass = (status?: string | null) => {
		switch ((status ?? '').toLowerCase()) {
			case 'completed':
			case 'success':
			case 'succeeded':
				return 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-400';
			case 'running':
			case 'in_progress':
			case 'active':
				return 'bg-blue-50 text-blue-700 dark:bg-blue-950/40 dark:text-blue-400';
			case 'waiting':
			case 'pending':
			case 'queued':
				return 'bg-amber-50 text-amber-700 dark:bg-amber-950/40 dark:text-amber-400';
			case 'failed':
			case 'error':
				return 'bg-red-50 text-red-700 dark:bg-red-950/40 dark:text-red-400';
			default:
				return 'bg-base-100 text-base-600 dark:bg-base-800 dark:text-base-300';
		}
	};
</script>

<div class="space-y-3">
	<div class="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
		<div class="flex items-center gap-2">
			<select
				bind:value={selectedAgentId}
				class="rounded-xl bg-base-50 dark:bg-base-850 border border-base-200 dark:border-base-800 px-3 py-1.5 text-sm outline-none"
			>
				<option value="">全部代理</option>
				{#if selectedAgentId && !agents.some((agent) => agent.id === selectedAgentId)}
					<option value={selectedAgentId}>{selectedAgentId}（已删除或不可用）</option>
				{/if}
				{#each agents as agent (agent.id)}
					<option value={agent.id}>{agent.name}</option>
				{/each}
			</select>
			<button
				type="button"
				on:click={() => loadSessions()}
				disabled={loading}
				class="px-3 py-1.5 rounded-xl text-xs bg-base-100 hover:bg-base-200 dark:bg-base-850 dark:hover:bg-base-800 disabled:opacity-50 transition"
			>
				{loading ? '刷新中…' : '刷新'}
			</button>
		</div>
		<p class="text-xs text-base-500 dark:text-base-400">
			执行记录由 AI 调用产生，只读查看；点击记录打开对应会话。
		</p>
	</div>

	{#if error}
		<div
			class="rounded-xl bg-red-50 dark:bg-red-950/30 border border-red-200 dark:border-red-900 px-3 py-2 text-xs text-red-600 dark:text-red-400 flex items-center justify-between gap-2"
		>
			<span>{error}</span>
			<button type="button" class="underline shrink-0" on:click={() => loadSessions()}>重试</button>
		</div>
	{/if}

	{#if loading && sessions.length === 0}
		<div
			class="rounded-2xl border border-base-200 dark:border-base-800 py-12 text-center text-sm text-base-500 dark:text-base-400"
		>
			加载执行记录中…
		</div>
	{:else if error && sessions.length === 0}
		<div
			class="rounded-2xl border border-red-200 dark:border-red-900 py-8 text-center text-xs text-red-600 dark:text-red-400"
		>
			执行记录加载失败，请检查权限或 Folder/子代理服务状态后点击“重试”。
		</div>
	{:else if sessions.length === 0}
		<div
			class="rounded-2xl border border-dashed border-base-300 dark:border-base-700 py-12 text-center text-sm text-base-500 dark:text-base-400"
		>
			暂无执行记录。当 AI 调用协作子代理后，这里会显示执行历史。
		</div>
	{:else}
		<div class="space-y-2">
			{#each sessions as session (session.id)}
				<a
					href="/c/{encodeURIComponent(session.chat_id)}"
					class="block rounded-2xl border border-base-200 dark:border-base-800 bg-base-0 dark:bg-base-900 hover:border-base-400 dark:hover:border-base-600 px-4 py-3 transition"
				>
					<div class="flex flex-wrap items-center justify-between gap-2">
						<div class="flex items-center gap-2 min-w-0">
							<span class="font-medium text-sm text-base-900 dark:text-base-100 truncate">
								{session.agent_name || session.agent_id}
							</span>
							<span class="px-2 py-0.5 rounded-full text-xs {statusClass(session.status)} shrink-0">
								{statusLabel(session.status)}
							</span>
						</div>
						<span class="text-xs text-base-500 dark:text-base-400 shrink-0">
							更新于 {formatTime(session.updated_at)}
						</span>
					</div>
					<div
						class="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-base-600 dark:text-base-400"
					>
						<span
							>来源 Folder：{folderName(session.source_folder_id, session.source_folder_name)}</span
						>
						<span
							>目标 Folder：{folderName(
								session.target_folder_id,
								(session as any).target_folder_name
							)}</span
						>
					</div>
				</a>
			{/each}
		</div>
	{/if}
</div>
