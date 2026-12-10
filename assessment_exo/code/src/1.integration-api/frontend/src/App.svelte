<script>
  import { onMount } from 'svelte';

  let state = { clients: [], messages: [], tickets: [], proposals: [], effects: [], runtime: {} };
  let email = '';
  let messageId = '';
  let ticketId = '';
  let proposal = null;
  let fields = {};
  let action = 'nouveau';
  let questions = '';
  let pending = false;
  let notice = '';
  let error = '';
  let dirty = false;
  let selected = [];
  let batchResults = [];
  const labels = {
    titre: 'Titre', resume: 'Résumé', application: 'Application',
    symptome: 'Symptôme', impact: 'Impact déclaré', categorie: 'Catégorie',
    priorite: 'Priorité de revue'
  };
  const errors = {
    imap_disabled: 'Réception IMAP désactivée : configurer .env puis redémarrer le service.',
    imap_sync_failed: 'Synchronisation IMAP échouée. Vérifier le serveur et les paramètres sans publier les secrets.',
    imap_connection_failed: 'Connexion IMAP impossible ou interrompue. Vérifier l’écoute IMAP, l’hôte et le port ; un processus lancé ne suffit pas.',
    imap_tls_failed: 'Échec TLS IMAP. Vérifier le transport et le certificat. Le mode clair est réservé explicitement à 127.0.0.1.',
    imap_auth_failed: 'Login IMAP refusé. Vérifier localement le compte et les paramètres. Avec go-localmail : déposer un email synthétique autorisé avant le login support, après chaque redémarrage.',
    imap_mailbox_failed: 'Ouverture de boîte refusée. Vérifier la présence de INBOX et son accès en lecture seule.',
    imap_protocol_failed: 'Réponse IMAP incompatible ou connexion interrompue. Vérifier la compatibilité du serveur, sans publier sa réponse brute.',
    imap_uid_metadata: 'Métadonnées UID IMAP absentes ou invalides. Vérifier la compatibilité du serveur ; aucun curseur avancé.',
    imap_metadata: 'Métadonnées FETCH IMAP invalides. Aucun curseur avancé.',
    imap_body: 'Réponse de lecture IMAP invalide. Aucun curseur avancé.',
    imap_socket_timeout: 'Une opération réseau IMAP a dépassé son délai. Vérifier transport et disponibilité, sans augmenter les bornes.',
    imap_deadline: 'La réception IMAP a dépassé son échéance globale. Aucun résultat ni curseur validé.',
    imap_response_budget: 'La réponse IMAP dépasse le budget autorisé. Ne pas augmenter les bornes pour contourner ce refus.',
    imap_config_budget: 'La configuration IMAP dépasse le budget local ; vérifier le fichier côté serveur sans afficher ses valeurs.',
    imap_batch_budget: 'Collecte IMAP refusée : lot hors limite ou travailleur encore occupé.',
    imap_worker_start_failed: 'Le travailleur IMAP ne démarre pas. Vérifier l’interpréteur et l’installation côté serveur.',
    imap_worker_failed: 'Le travailleur IMAP s’est arrêté anormalement. Aucun résultat ni curseur validé.',
    imap_worker_result: 'Le travailleur IMAP a retourné un résultat invalide. Vérifier l’installation côté serveur.',
    imap_cleanup_failed: 'Le nettoyage du travailleur IMAP a échoué. Vérifier les processus côté serveur avant de réessayer.',
    storage_failed: 'Le stockage SQLite local a échoué. Opérations bloquées ; vérifier le disque et les permissions côté serveur, puis redémarrer. Ne pas supprimer la base pour contourner un budget.',
    imap_busy: 'Une synchronisation est déjà en cours.',
    imap_still_running: 'Le travailleur IMAP termine encore son opération. Consulter de nouveau l’état.',
    message_budget: 'La capacité mémoire des messages est atteinte.',
    domain_contract: 'Référence, version ou contenu incompatible. Recharger la fiche enregistrée avant de réessayer.',
    llm_contract_pending: 'La préparation IA n’est pas encore disponible.',
    llm_disabled: 'Préparation IA désactivée : activation explicite dans .env requise.',
    request_budget: 'Le budget de quatre appels IA du service est épuisé.',
    input_budget: 'Le contexte dépasse la limite de 8 192 octets : réduire l’historique ou préparer manuellement.',
    response_budget: 'La réponse du fournisseur dépasse la taille autorisée ; aucune fiche reçue.',
    response_encoding: 'Le fournisseur a retourné un encodage de transport non accepté ; aucune fiche reçue.',
    inference_deadline: 'Le délai local est dépassé ; cela ne garantit pas l’arrêt de la génération distante.',
    api_busy: 'Le service est occupé. Réessayer explicitement.',
    request_size: 'Le contenu envoyé est trop grand.'
  };
  const mailStages = {
    config: 'configuration', connect: 'connexion', login: 'authentification',
    select: 'ouverture en lecture seule', metadata: 'métadonnées',
    fetch_headers: 'lecture des en-têtes', fetch_body: 'lecture du message',
    collect: 'collecte', worker_start: 'démarrage du travailleur',
    worker_result: 'résultat du travailleur', cleanup: 'nettoyage'
  };

  async function api(path, method = 'GET', body) {
    const response = await fetch(path, {
      method,
      ...(body !== undefined ? {
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body)
      } : {})
    });
    const data = await response.json();
    if (!response.ok) {
      const message = typeof data.error === 'string' && Object.hasOwn(errors, data.error)
        ? errors[data.error] : `Opération refusée (HTTP ${response.status}).`;
      const stage = typeof data.stage === 'string' && Object.hasOwn(mailStages, data.stage)
        ? ` Étape : ${mailStages[data.stage]}.` : '';
      throw new Error(message + stage);
    }
    return data;
  }

  async function refresh() {
    state = await api('/api/state');
    if (!email) email = state.clients[0] || '';
    // Ne pas remplacer la fiche en cours d'édition lors d'une lecture de l'état.
  }

  async function perform(work) {
    if (pending) return;
    pending = true;
    error = '';
    notice = '';
    try { await work(); } catch (cause) { error = cause.message; }
    finally { pending = false; }
  }

  function mayLeave() {
    return !dirty || window.confirm('Abandonner les corrections non enregistrées ?');
  }

  function selectClient(value) {
    if (!mayLeave()) return;
    email = value;
    messageId = '';
    ticketId = '';
    proposal = null;
    selected = [];
    batchResults = [];
    dirty = false;
  }

  function selectMessage(message) {
    if (!mayLeave()) return;
    messageId = message.id;
    ticketId = '';
    proposal = null;
    dirty = false;
  }

  function loadProposal(value) {
    proposal = value;
    fields = { ...value.fields };
    action = value.action;
    questions = (fields.questions || []).join('\n');
    dirty = false;
  }

  function reopen(value) {
    if (!mayLeave()) return;
    messageId = value.message_id;
    ticketId = value.ticket_id || '';
    loadProposal(value);
  }

  async function prepare(mode) {
    if (!mayLeave()) return;
    loadProposal(await api('/api/proposals', 'POST', {
      message_id: messageId, ticket_id: ticketId || null, mode
    }));
    await refresh();
    notice = mode === 'manuel' ? 'Fiche manuelle préparée, aucun appel IA.' : 'Proposition IA reçue ; à examiner.';
  }

  async function save() {
    const value = await api(`/api/proposals/${proposal.id}`, 'PATCH', {
      version: proposal.version, fields: {
        ...fields, questions: questions.split('\n').map(x => x.trim()).filter(Boolean)
      }, action
    });
    loadProposal(value);
    await refresh();
    notice = 'Corrections enregistrées ; aucun effet appliqué au ticket.';
  }

  async function validate() {
    if (dirty) await save();
    const result = await api(`/api/proposals/${proposal.id}/apply`, 'POST', {
      version: proposal.version, action_id: `${proposal.id}-v${proposal.version}`
    });
    await refresh();
    loadProposal(state.proposals.find(x => x.id === proposal.id));
    notice = `Décision appliquée : ${result.effect.id}. Consulter le ticket et l’effet avant/après.`;
  }

  onMount(() => { perform(refresh); });
</script>

<header>
  <h1>Qualification du support applicatif</h1>
  <p>Prototype local — {state.runtime.memory_only === false
    ? 'état conservé dans SQLite sous tmp/ ; aucune décision rejouée au redémarrage.'
    : 'état en mémoire uniquement pour cette instance.'}</p>
  <div class="toolbar">
    <button disabled={pending} onclick={() => perform(refresh)}>Actualiser l’affichage</button>
    <button disabled={pending || state.runtime.imap_busy} onclick={() => perform(async () => {
      const result = await api('/api/sync', 'POST', {});
      await refresh();
      notice = `${result.scanned} UID examiné(s), ${result.imported} email(s) importé(s), ${result.rejected} rejeté(s). ${result.scanned === 0 ? 'Aucun nouvel email.' : ''} Aucun appel IA.`;
    })}>Recevoir les emails IMAP</button>
    <span>Appels IA : {state.runtime.calls || 0} / {state.runtime.max_calls || 4}</span>
  </div>
  {#if notice}<p role="status">{notice}</p>{/if}
  {#if error}<p class="error" role="alert">{error}</p>{/if}
</header>

<main>
  <nav aria-label="Clients connus">
    <h2>Clients</h2>
    {#each state.clients as client}
      <button class:selected={email === client} disabled={pending}
        onclick={() => selectClient(client)}>{client}</button>
    {/each}
    <p>L’email est l’identifiant du client.</p>
  </nav>

  <section aria-label="Discussion">
    <h2>Discussion — {email}</h2>
    <p>Messages dans l’ordre d’import ; dates déclarées par les expéditeurs.</p>
    {#if !state.messages.some(m => m.email === email)}
      <p>Aucun email reçu. Configurer la boîte IMAP puis synchroniser explicitement.</p>
    {/if}
    {#each state.messages.filter(m => m.email === email) as message}
      <article class:selected={message.id === messageId}>
        <button disabled={pending} onclick={() => selectMessage(message)}>
          {message.id} — {message.subject || 'Sans objet'}
        </button>
        <p>{message.date} — {message.email}</p>
        <pre>{message.text}</pre>
        {#each (state.priorities || []).filter(p => p.message_id === message.id) as priority}
          <p>Revue illustrative : règles {priority.rules} / classifieur {priority.classifier}.
            Ne décide ni de la gravité réelle ni d’une clôture.</p>
        {/each}
      </article>
    {/each}
    {#if messageId}
      <label>Affaire concernée
        <select bind:value={ticketId} disabled={pending || proposal !== null}>
          <option value="">Nouvelle affaire / demande à préciser</option>
          {#each state.tickets.filter(t => t.email === email) as ticket}
            <option value={ticket.id}>{ticket.id} — {ticket.fields.titre || 'Sans titre'} ({ticket.status})</option>
          {/each}
        </select>
      </label>
      <div class="toolbar">
        <button disabled={pending} onclick={() => perform(() => prepare('manuel'))}>Préparer manuellement</button>
        <button disabled={pending || !state.runtime.llm_enabled}
          onclick={() => perform(() => prepare('llm'))}>Préparer avec l’IA</button>
      </div>
    {/if}
    <h3>Tickets du client</h3>
    {#each state.tickets.filter(t => t.email === email) as ticket}
      <p>{ticket.id} — {ticket.fields.titre || 'Sans titre'} : {ticket.status}, version {ticket.version}</p>
    {/each}
  </section>

  <section aria-label="Qualification">
    <h2>Fiche et décision</h2>
    <div class="toolbar">
      {#each state.proposals.filter(p => p.email === email) as saved}
        <label><input type="checkbox" value={saved.id} bind:group={selected}
          disabled={pending || saved.status === 'appliquee'} />Lot {saved.id}</label>
        <button disabled={pending} onclick={() => reopen(saved)}>
          {saved.id} — {saved.status}
        </button>
      {/each}
    </div>
    <button disabled={pending || selected.length === 0 || selected.length > 8}
      onclick={() => perform(async () => {
        if (!mayLeave()) return;
        const items = state.proposals.filter(p => selected.includes(p.id)).map(p => ({
          proposal_id: p.id, version: p.version, action_id: `${p.id}-v${p.version}`
        }));
        batchResults = (await api('/api/batch/apply', 'POST', { items })).results;
        await refresh();
        if (proposal) loadProposal(state.proposals.find(p => p.id === proposal.id));
        selected = [];
        notice = 'Bilan de lot reçu ; vérifier les effets individuels.';
      })}>Appliquer le lot sélectionné (8 maximum)</button>
    {#each batchResults as result}
      <p>{result.proposal_id} : {result.status} — effet {result.effect?.id || 'absent'}
        {result.technical_error || ''}</p>
    {/each}
    {#if proposal}
      <p>{proposal.id}, version {proposal.version}, source {proposal.provenance}, état {proposal.status}</p>
      {#if proposal.technical.status}
        <p>Extraction : {proposal.technical.status} — modèle {proposal.technical.model || 'non renseigné'}.
          Origine des champs : {proposal.technical.fields_source}.</p>
        <details>
          <summary>Provenance technique</summary>
          <pre>{JSON.stringify(proposal.technical, null, 2)}</pre>
        </details>
      {/if}
      {#each Object.entries(labels) as [key, label]}
        <label>{label}
          <textarea bind:value={fields[key]} maxlength="2048" disabled={pending || proposal.status === 'appliquee'}
            oninput={() => dirty = true}></textarea>
        </label>
      {/each}
      <label>Questions ouvertes (une par ligne)
        <textarea bind:value={questions} disabled={pending || proposal.status === 'appliquee'}
          oninput={() => dirty = true}></textarea>
      </label>
      <h3>Éléments sources proposés</h3>
      {#each fields.sources || [] as source}
        <blockquote>
          <label>Message source
            <input bind:value={source.message_id} maxlength="32"
              disabled={pending || proposal.status === 'appliquee'} oninput={() => dirty = true} />
          </label>
          <label>Extrait proposé
            <textarea bind:value={source.extrait} maxlength="1024"
              disabled={pending || proposal.status === 'appliquee'} oninput={() => dirty = true}></textarea>
          </label>
        </blockquote>
      {/each}
      <label>Suite choisie
        <select bind:value={action} disabled={pending || proposal.status === 'appliquee'}
          onchange={() => dirty = true}>
          {#if !proposal.ticket_id}<option value="nouveau">Créer un ticket</option>{/if}
          {#if proposal.ticket_id}
            <option value="complement">Compléter / rouvrir le ticket</option>
            <option value="cloture">Clôturer le ticket</option>
          {/if}
          <option value="precision">Préparer une demande de précision, sans envoi</option>
        </select>
      </label>
      <div class="toolbar">
        <button disabled={pending || proposal.status === 'appliquee'} onclick={() => perform(save)}>Enregistrer les corrections</button>
        <button disabled={pending || proposal.status === 'appliquee'} onclick={() => perform(validate)}>Valider et appliquer</button>
      </div>
      {#if dirty}<p>Corrections non enregistrées.</p>{/if}
    {:else}
      <p>Sélectionner un message puis préparer une fiche. Une proposition n’est pas un effet sur le ticket.</p>
    {/if}
    <h3>Effets observables</h3>
    {#each state.effects.filter(e => state.proposals.some(p => p.id === e.proposal_id && p.email === email)) as effect}
      <details>
        <summary>{effect.id} — {effect.action} — {effect.ticket_id || 'Précision locale'}</summary>
        <pre>{JSON.stringify({ avant: effect.before, apres: effect.after }, null, 2)}</pre>
      </details>
    {/each}
  </section>
</main>
