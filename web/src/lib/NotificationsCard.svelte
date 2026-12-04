<script lang="ts">
	import { i18n, LANGUAGES, tx } from '#lib/i18n/index.svelte.ts';
	import { srv } from '#lib/i18n/serverText.ts';
	import { ask } from '#lib/dialogs.svelte.ts';
	import { ApiError, del, get, patch, post, type S } from './api.ts';

	// Where Fetchbox sends a short message when something happens (Discord, email, a webhook).
	type Target = S['TargetOut'];
	let targets = $state<Target[]>([]);
	let events = $state<S['EventKindOut'][]>([]);
	let results = $state<Record<string, S['TestResult']>>({});
	let editing = $state<string | null>(null); // a target id, or 'new'
	const blank = () => ({
		kind: 'discord',
		name: 'Discord',
		url: '',
		secret: '',
		// email
		host: '',
		port: '587',
		username: '',
		password: '',
		to: '',
		sender: '',
		events: [] as string[],
		language: i18n.lang as string // its messages' language: the reader's, to start
	});
	let draft = $state(blank());
	let busy = $state('');
	let error = $state('');

	const KINDS: Record<string, { label: string; field: string; placeholder: string; help: string }> = {
		discord: {
			label: 'Discord',
			field: 'webhook_url',
			placeholder: 'https://discord.com/api/webhooks/…',
			get help() {
				return tx.discord_help;
			}
		},
		email: {
			get label() {
				return tx.email_label;
			},
			field: 'host',
			placeholder: 'smtp.gmail.com',
			get help() {
				return tx.email_help;
			}
		},
		webhook: {
			label: 'Webhook',
			field: 'url',
			placeholder: 'http://homeassistant.local:8123/api/webhook/fetchbox',
			get help() {
				return tx.webhook_help;
			}
		}
	};

	async function load() {
		try {
			[targets, events] = await Promise.all([
				get<Target[]>('/notifications/targets'),
				get<S['EventKindOut'][]>('/notifications/events')
			]);
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		}
	}
	$effect(() => {
		load();
	});

	async function act(name: string, fn: () => Promise<unknown>) {
		busy = name;
		error = '';
		try {
			await fn();
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		} finally {
			busy = '';
		}
	}

	function startAdd() {
		draft = { ...blank(), events: events.filter((e) => e.default).map((e) => e.event) };
		editing = 'new';
	}
	function startEdit(t: Target) {
		const v = (k: string) => String(t.settings[k] ?? '');
		draft = {
			...blank(),
			kind: t.kind,
			name: t.name,
			url: v(KINDS[t.kind]?.field ?? 'url'),
			secret: v('secret'),
			host: v('host'),
			port: v('port') || '587',
			username: v('username'),
			password: v('password'), // the mask: sent back, it keeps the password
			to: v('to'),
			sender: v('sender'),
			events: [...t.events],
			language: t.language ?? 'en'
		};
		editing = t.id;
	}
	function toggleEvent(ev: string, on: boolean) {
		draft.events = on ? [...draft.events, ev] : draft.events.filter((e) => e !== ev);
	}

	const save = (e: SubmitEvent) => {
		e.preventDefault();
		act('save', async () => {
			const orNull = (x: string) => x.trim() || null;
			const settings: Record<string, string | number | null> =
				draft.kind === 'email'
					? {
							host: draft.host.trim(),
							port: Number(draft.port) || 587,
							username: orNull(draft.username),
							password: orNull(draft.password),
							to: draft.to.trim(),
							sender: orNull(draft.sender)
						}
					: { [KINDS[draft.kind].field]: draft.url.trim() };
			if (draft.kind === 'webhook') settings.secret = orNull(draft.secret);
			const body = { name: draft.name.trim(), settings, events: draft.events, language: draft.language };
			const row =
				editing === 'new'
					? await post<Target>('/notifications/targets', { kind: draft.kind, ...body })
					: await patch<Target>(`/notifications/targets/${editing}`, body, targets.find((t) => t.id === editing)?.etag);
			editing = null;
			results[row.id] = await post<S['TestResult']>(`/notifications/targets/${row.id}/test`);
			await load();
		});
	};
	const test = (t: Target) =>
		act(`test-${t.id}`, async () => {
			results[t.id] = await post<S['TestResult']>(`/notifications/targets/${t.id}/test`);
			await load();
		});
	const toggle = (t: Target) =>
		act(`en-${t.id}`, async () => {
			await patch(`/notifications/targets/${t.id}`, { enabled: !t.enabled }, t.etag);
			await load();
		});
	const remove = async (t: Target) => {
		if (!(await ask(tx.stop_sending_confirm(t.name), tx.remove, true))) return;
		act(`rm-${t.id}`, async () => {
			await del(`/notifications/targets/${t.id}`, undefined, t.etag);
			await load();
		});
	};
	const label = (ev: string) => srv(events.find((e) => e.event === ev)?.label ?? ev);
</script>

<div class="stack">
	<p class="muted small">{tx.get_a_message_when_something_finishes}</p>
	{#if error}<p class="notice error">{error}</p>{/if}

	{#each targets as t (t.id)}
		<div class="card stack target">
			<div class="spread">
				<div>
					<strong>{t.name}</strong> <span class="badge">{KINDS[t.kind]?.label ?? t.kind}</span>
					{#if !t.enabled}<span class="badge">{tx.off}</span>{/if}
					<div class="muted small">{t.events.map(label).join(' · ') || tx.no_events_chosen}</div>
				</div>
				<div class="row">
					<button class="small" onclick={() => test(t)} disabled={!!busy}>{busy === `test-${t.id}` ? tx.sending_ellipsis : tx.send_a_test}</button>
					<button class="small" onclick={() => (editing === t.id ? (editing = null) : startEdit(t))} disabled={!!busy}>
						{editing === t.id ? tx.cancel : tx.edit}
					</button>
					<button class="small" onclick={() => toggle(t)} disabled={!!busy}>{t.enabled ? tx.turn_off : tx.turn_on}</button>
					<button class="small danger" onclick={() => remove(t)} disabled={!!busy}>{tx.remove}</button>
				</div>
			</div>
			{#if results[t.id]}<p class="notice {results[t.id].ok ? '' : 'error'} small">{results[t.id].message}</p>{/if}
			{#if t.last_error && !results[t.id]}<p class="notice warn small">{tx.last_message_failed(t.last_error)}</p>{/if}
			{#if editing === t.id}{@render form()}{/if}
		</div>
	{/each}

	{#if editing === 'new'}
		<div class="card stack">{@render form()}</div>
	{:else}
		<div><button onclick={startAdd} disabled={!!busy || events.length === 0}>{tx.add_a_notification}</button></div>
	{/if}
</div>

{#snippet form()}
	<form class="stack" onsubmit={save}>
		{#if editing === 'new'}
			<div class="row seg" role="radiogroup" aria-label={tx.kind}>
				{#each Object.entries(KINDS) as [k, v] (k)}
					<button type="button" role="radio" aria-checked={draft.kind === k} class:on={draft.kind === k}
						onclick={() => ((draft.kind = k), (draft.name = v.label))}>{v.label}</button>
				{/each}
			</div>
		{/if}
		{#if draft.kind === 'email'}
			<div class="row">
				<label class="grow">{tx.name} <input bind:value={draft.name} required /></label>
				<label class="grow2">{tx.send_to}
					<input bind:value={draft.to} required type="text" inputmode="email" placeholder={tx.you_example_com_several_separate_with} autocomplete="off" spellcheck="false" />
				</label>
			</div>
			<div class="row">
				<label class="grow2">{tx.mail_server}
					<input bind:value={draft.host} required placeholder={tx.smtp_gmail_com} autocomplete="off" spellcheck="false" />
				</label>
				<label class="port">{tx.port} <input bind:value={draft.port} required inputmode="numeric" placeholder="587" /></label>
			</div>
			<div class="row">
				<label class="grow">{tx.user_name} <input bind:value={draft.username} placeholder={tx.you_gmail_com} autocomplete="off" spellcheck="false" /></label>
				<label class="grow">{tx.password} <input bind:value={draft.password} type="password" placeholder={tx.app_password} autocomplete="new-password" /></label>
			</div>
			<label>{tx.from} <span class="muted small">{tx.optional_the_user_name_when_empty}</span>
				<input bind:value={draft.sender} placeholder={tx.fetchbox_example_com} autocomplete="off" spellcheck="false" />
			</label>
		{:else}
			<div class="row">
				<label class="grow">{tx.name} <input bind:value={draft.name} required /></label>
				<label class="grow2">
					{draft.kind === 'discord' ? tx.webhook_url : 'URL'}
					<input bind:value={draft.url} required placeholder={KINDS[draft.kind].placeholder} autocomplete="off" spellcheck="false" />
				</label>
			</div>
		{/if}
		<p class="muted small hint">{KINDS[draft.kind].help}</p>
		{#if draft.kind === 'webhook'}
			<label>{tx.secret} <span class="muted small">{tx.optional_sent_as_x_fetchbox_secret}</span>
				<input bind:value={draft.secret} autocomplete="off" />
			</label>
		{/if}
		<fieldset class="events">
			<legend>{tx.send_a_message_when}</legend>
			{#each events as ev (ev.event)}
				<label class="inline">
					<input type="checkbox" checked={draft.events.includes(ev.event)} onchange={(e) => toggleEvent(ev.event, e.currentTarget.checked)} />
					{srv(ev.label)}
				</label>
			{/each}
		</fieldset>
		<label class="inline">
			{tx.messages_in}
			<select bind:value={draft.language}>
				{#each LANGUAGES as l (l.code)}<option value={l.code} lang={l.code}>{l.name}</option>{/each}
			</select>
		</label>
		<div class="row">
			<button class="primary" disabled={!!busy}>{busy === 'save' ? tx.saving_ellipsis : tx.save_and_send_test}</button>
			{#if editing === 'new'}<button type="button" onclick={() => (editing = null)}>{tx.cancel}</button>{/if}
		</div>
	</form>
{/snippet}

<style>
	.target {
		gap: 0.5rem;
	}
	.target :global(.row) {
		flex-wrap: wrap;
	}
	.grow {
		flex: 1;
		min-width: 10rem;
	}
	.grow2 {
		flex: 2;
		min-width: 14rem;
	}
	.port {
		flex: 0 1 6rem;
		min-width: 5rem;
	}
	.seg {
		gap: 0.35rem;
	}
	.seg button.on {
		border-color: var(--accent);
		box-shadow: inset 0 0 0 1px var(--accent);
	}
	.hint {
		margin: 0;
	}
	.events {
		border: 1px solid var(--border);
		border-radius: var(--radius);
		padding: 0.5rem 0.75rem;
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(17rem, 1fr));
		gap: 0.3rem 1rem;
	}
	.inline {
		display: flex;
		gap: 0.5rem;
		align-items: center;
	}
</style>
