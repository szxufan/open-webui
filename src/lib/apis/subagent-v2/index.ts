import { WEBUI_BASE_URL } from '$lib/constants';

export type SubagentDefinition = {
	id: string;
	name: string;
	description?: string | null;
	model_id: string;
	folder_id: string;
	allowed_folder_ids?: string[] | null;
	web_search_enabled?: boolean;
	image_generation_enabled?: boolean;
	video_generation_enabled?: boolean;
	code_interpreter_enabled?: boolean;
	folder_name?: string | null;
	system_prompt?: string | null;
	folder_icon?: string | null;
	created_at?: number | string | null;
	updated_at?: number | string | null;
};

export type SubagentForm = {
	name: string;
	description: string;
	model_id: string;
	folder_id: string;
	allowed_folder_ids: string[];
	web_search_enabled: boolean;
	image_generation_enabled: boolean;
	video_generation_enabled: boolean;
	code_interpreter_enabled: boolean;
};

export type SubagentSession = {
	id: string;
	agent_id: string;
	agent_name?: string | null;
	chat_id: string;
	source_folder_id?: string | null;
	source_folder_name?: string | null;
	source_chat_id?: string | null;
	target_folder_id?: string | null;
	status?: string | null;
	created_at?: number | string | null;
	updated_at?: number | string | null;
};

const BASE_URL = `${WEBUI_BASE_URL}/api/v2/subagents`;

const request = async (token: string, path: string, options: RequestInit = {}) => {
	const res = await fetch(`${BASE_URL}${path}`, {
		...options,
		headers: {
			Accept: 'application/json',
			...(options.body !== undefined ? { 'Content-Type': 'application/json' } : {}),
			...(token ? { authorization: `Bearer ${token}` } : {}),
			...(options.headers ?? {})
		}
	});

	if (!res.ok) {
		let detail = res.statusText || `HTTP ${res.status}`;
		try {
			const body = await res.json();
			if (typeof body?.detail === 'string') {
				detail = body.detail;
			} else if (body?.detail !== undefined) {
				detail = JSON.stringify(body.detail);
			}
		} catch {
			// Ignore non-JSON error bodies and fall back to status text.
		}
		throw new Error(detail);
	}

	if (res.status === 204) return null;
	const text = await res.text();
	return text ? JSON.parse(text) : null;
};

export const getSubagents = async (token: string = ''): Promise<SubagentDefinition[]> => {
	const res = await request(token, '');
	return Array.isArray(res) ? res : [];
};

export const createSubagent = async (
	token: string,
	form: SubagentForm
): Promise<SubagentDefinition> => {
	return request(token, '', {
		method: 'POST',
		body: JSON.stringify(form)
	});
};

export const getSubagent = async (token: string, id: string): Promise<SubagentDefinition> => {
	return request(token, `/${encodeURIComponent(id)}`);
};

export const updateSubagent = async (
	token: string,
	id: string,
	form: SubagentForm
): Promise<SubagentDefinition> => {
	return request(token, `/${encodeURIComponent(id)}`, {
		method: 'PUT',
		body: JSON.stringify(form)
	});
};

export const deleteSubagent = async (token: string, id: string): Promise<void> => {
	await request(token, `/${encodeURIComponent(id)}`, {
		method: 'DELETE'
	});
};

export const getSubagentSessions = async (
	token: string,
	agentId?: string
): Promise<SubagentSession[]> => {
	const query = agentId ? `?agent_id=${encodeURIComponent(agentId)}` : '';
	const res = await request(token, `/sessions${query}`);
	return Array.isArray(res) ? res : [];
};
