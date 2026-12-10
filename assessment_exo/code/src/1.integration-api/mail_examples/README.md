# Emails d'exemple — NEUTRINO

Vingt emails entièrement fictifs, en deux lots : les dix messages existants
dans `preload/`, chargés au démarrage, et dix nouveaux messages dans `new/`,
non préchargés. NEUTRINO désigne ici une application cloud imaginaire : ces
messages ne documentent pas les incidents d'un produit réel.

Noms, adresses, horaires, nombres, références de dossiers et formulations sont
inventés. Aucun message réel, journal technique, identifiant d'auteur, jeton ou
capture n'a été recopié. 

Chaque email porte une mention de son caractère fictif dans le corps. Les
sources inspirent les symptômes, pas un diagnostic ou un état actuel des
produits.

## Lot préchargé — `preload/`

| Email | Expéditeur | Sujet |
| --- | --- | --- |
| [01](preload/01-neutrino-service-indisponible.eml) | Alice | Panne collective, erreur 502 et échéance métier |
| [02](preload/02-neutrino-tableau-de-bord-lent.eml) | Bob | Lenteur lors du changement d'espace |
| [03](preload/03-neutrino-boucle-connexion.eml) | Alice | Retour au formulaire de connexion sans erreur |
| [04](preload/04-neutrino-menu-utilisateur-masque.eml) | Bob | Menu utilisateur masqué dans une page |
| [05](preload/05-neutrino-export-csv-incomplet.eml) | Alice | Colonnes manquantes dans un export CSV |
| [06](preload/06-neutrino-depot-fichiers-bloque.eml) | Bob | Dépôt à 100 %, finalisation bloquée et fichiers absents |
| [07](preload/07-neutrino-modifications-non-enregistrees.eml) | Alice | Sauvegarde annoncée, document téléchargé non actualisé |
| [08](preload/08-neutrino-acces-espace-refuse.eml) | Bob | Accès refusé à un espace malgré une appartenance déclarée |
| [09](preload/09-neutrino-menu-mobile-inutilisable.eml) | Bob | Sélection d'espace inutilisable sur mobile |
| [10](preload/10-neutrino-relance-panne-revenue.eml) | Alice | Relance du 01 après un rétablissement temporaire |

## Nouveaux messages — `new/`

| Email | Expéditeur | Sujet |
| --- | --- | --- |
| [11](new/11-neutrino-recherche-resultats-absents.eml) | Alice | Recherche vide malgré des dossiers accessibles par favoris |
| [12](new/12-neutrino-notifications-repetees.eml) | Bob | Notifications répétées pour un seul commentaire |
| [13](new/13-neutrino-export-colonnes-retablies.eml) | Alice | Retour de résolution sur l'export du 05, vérification limitée |
| [14](new/14-neutrino-invitation-inutilisable.eml) | Bob | Invitation immédiatement annoncée expirée |
| [15](new/15-neutrino-date-decalee.eml) | Alice | Échéance différente entre fiche et calendrier |
| [16](new/16-neutrino-tri-non-conserve.eml) | Bob | Tri perdu au retour d'une fiche, indicateur incohérent |
| [17](new/17-neutrino-demande-a-preciser.eml) | Alice | Demande vague nécessitant des précisions |
| [18](new/18-neutrino-depot-fichier-toujours-bloque.eml) | Bob | Complément du 06, dépôt toujours bloqué après nouvel essai |
| [19](new/19-neutrino-impression-page-vide.eml) | Alice | Impression/PDF incomplet malgré une fiche lisible en ligne |
| [20](new/20-neutrino-action-clavier-inaccessible.eml) | Bob | Validation inaccessible au clavier |

## Format et utilisation

- Un message complet par fichier `.eml`, en UTF-8, avec seulement `From`, `To`,
  `Date`, `Message-ID`, `Subject` et les trois en-têtes MIME nécessaires à l'UTF-8.
  Aucun `Reply-To`, en-tête personnalisé ou en-tête de transport simulé.
  Corps `text/plain`, sans pièce
  jointe, image distante, contenu HTML ou secret.
- Les sujets sont ASCII pour rester lisibles sans encodage d'en-tête supplémentaire ;
  les corps accentués utilisent `charset=UTF-8` et `Content-Transfer-Encoding: 8bit`.
  Les fichiers locaux utilisent LF ; un transport SMTP doit sérialiser en CRLF.
- Les vingt identifiants de message sont uniques. Le 10 référence le 01,
  le 13 référence le 05 et le 18 référence le 06 par `In-Reply-To` et `References` ;
  les autres sont des signalements indépendants.
  Ces en-têtes ne constituent pas une instruction de fusion automatique de tickets.
- Les deux expéditeurs sont ceux déjà admis par l'application :
  `alice@client.example` et `bob@client.example`, cinq messages chacun par lot.
  Le destinataire est toujours `support@service.example`.
- `sh run.sh` lance go-localmail et appelle `seed_local_mail.py` via le `Procfile`
  avant le démarrage web. Ce script attend le SMTP local, puis dépose les dix `.eml`
  de `preload/` seulement, sans parcours récursif : `new/` n'est pas envoyé.
  Le dépôt suit l'ordre des noms, uniquement sur `127.0.0.1:2025`. Les en-têtes, identifiants,
  références et corps sont conservés ; les fins de ligne sont normalisées en CRLF.
  Aucun appel IA, envoi distant ou import IMAP automatique.
  Une synchronisation IMAP n'examine que huit UID candidats au plus : dix messages
  disponibles nécessitent au moins deux synchronisations, davantage si la boîte
  contient aussi d'autres messages.
- **L'utilitaire actuel `send_local_mail.py` lit un corps texte brut, pas un EML.**
  Lui passer un `.eml` insérerait ses en-têtes dans le corps d'un nouvel email.
  Utiliser `preload/example-mail.txt` avec cet utilitaire ; le chargeur EML distinct
  `seed_local_mail.py` ignore ce fichier texte et ce README.
- Ne pas lancer le chargeur plusieurs fois sur la même instance : chaque exécution
  dépose à nouveau les messages. Après redémarrage de go-localmail, sa validité UID
  constante reste incompatible avec une garantie de reprise sur la même base SQLite.
  Le chargeur ne supprime ni la base applicative ni ses curseurs.

## Sources d'inspiration

| Messages | Source publique | Motif retenu |
| --- | --- | --- |
| 01, 10 | [Nextcloud — 502 Bad Gateway from Nginx Reverse Proxy with Nextcloud AIO](https://help.nextcloud.com/t/502-bad-gateway-from-nginx-reverse-proxy-with-nextcloud-aio/242644) | Accès remplacé par une erreur 502, incident récurrent après un retour du service |
| 02 | [Gitea #35062 — Slow page load when switching from user to organization view](https://github.com/go-gitea/gitea/issues/35062) | Une vue personnelle rapide mais une vue d'organisation lente |
| 03, 08 | [Nextcloud #56165 — Login loop after upgrade to 32.0.1](https://github.com/nextcloud/server/issues/56165) | Accès incohérent entre nouvelles connexions et sessions existantes ; variante d'autorisation 403 librement inventée pour le 08 |
| 04, 09 | [Gitea #24460 — User dropdown hidden on context row](https://github.com/go-gitea/gitea/issues/24460) | Menu tronqué ou masqué ; variante tactile et mobile librement inventée pour le 09 |
| 05 | [Metabase #19889 — Empty/missing columns on export](https://github.com/metabase/metabase/issues/19889) | Décalage entre colonnes affichées et exportées après modification d'une vue |
| 06 | [Nextcloud #41066 — Stuck on Processing Files after folder upload](https://github.com/nextcloud/server/issues/41066) | Progression à 100 %, finalisation bloquée et dépôt incomplet |
| 07 | [Nextcloud DocumentServer #12 — Changes shown in OnlyOffice but missing from Files](https://github.com/nextcloud/documentserver_community/issues/12) | Écart entre contenu visible dans l'éditeur et version téléchargée |

