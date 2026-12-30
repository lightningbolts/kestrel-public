// The text of the Privacy policy and the Terms of service (K-733, decision 0707; rewritten in fuller
// form by K-936, decision 0837). Contact sections list no mailing address and Washington law governs,
// by the owner's answers of 2026-12-10. The plan list, the saved chats text, and the MCP token
// lifetimes are carried over from the first version. Edit here by hand.
//
// In the text, **Label.** starts a bold lead-in and {CONTACT} is the contact address, which the page
// fills in from SCRAPER_CONTACT_EMAIL, the one address the site publishes (decision 0027).

export type LegalBlock = { kind: "p"; text: string } | { kind: "ul"; items: string[] };
export type LegalSection = { id: string; title: string; blocks: LegalBlock[] };

/** The date both documents took effect, and the line each page shows under its title. */
export const LEGAL_EFFECTIVE = "2026-12-22";
export const LEGAL_DATE_LINE = "Effective date and last updated: December 22, 2026.";

export const PRIVACY_SECTIONS: LegalSection[] = [
  {
    "id": "summary",
    "title": "The short version",
    "blocks": [
      {
        "kind": "p",
        "text": "Click Platforms LLC (\"Click,\" \"we,\" \"us\") owns and runs Kestrel at kestrel.joinclick.co. This policy explains what information Kestrel handles about you, why, who receives it, how long it is kept, and what you can do about it."
      },
      {
        "kind": "ul",
        "items": [
          "You can read Kestrel's public pages without an account.",
          "We do not sell or rent personal information, show ads, or use advertising or analytics trackers.",
          "We do not use your workspace content to train AI models.",
          "We do not keep the street address you enter to find your districts.",
          "Teammates can see shared work. Owners, admins, and editors can also see which bills members opened.",
          "If you use your own AI key, your question and the data needed to answer it go to the AI provider you chose. Some saved answers about public data can be seen by other readers.",
          "Email {CONTACT} to see, correct, export, or delete your information. We handle these requests by hand."
        ]
      }
    ]
  },
  {
    "id": "scope",
    "title": "When this policy applies",
    "blocks": [
      {
        "kind": "p",
        "text": "This policy covers Kestrel's public site, accounts, workspaces, emails, reports, embeds, and assistant connection. It does not cover other companies' sites and services, even when Kestrel links to them."
      },
      {
        "kind": "p",
        "text": "**Your Click account.** Kestrel uses Click's account service for sign-in. The same session covers joinclick.co and its subdomains, including Click's other app. This policy covers how Kestrel uses that account."
      },
      {
        "kind": "p",
        "text": "**Workspaces run by an organization.** The workspace owner's organization decides what goes into its workspace and who can see it. We process that content for the organization. If you ask us about information in a workspace you do not control, we may send your request to the workspace owner."
      }
    ]
  },
  {
    "id": "collect",
    "title": "Information we collect",
    "blocks": [
      {
        "kind": "p",
        "text": "**Account information.** We keep your account ID, email address, and name, if you or your sign-in provider gave us one. You can add a profile picture. We also keep settings such as how you like bills to open. Passwords are handled by the account service, not stored by Kestrel."
      },
      {
        "kind": "p",
        "text": "**Workspace information.** Depending on what you use, we store:"
      },
      {
        "kind": "ul",
        "items": [
          "workspace names, members, roles, clients, and client guests;",
          "bill lists, positions, priorities, assignments, followed legislators, and alert rules;",
          "notes, notes placed on bill text, amendment drafts, versions, and comments;",
          "reports, schedules, and finished report files;",
          "lobbying activity entries, which can include contacts, attendees, places, dates, expenses, clients, and bills, and whether a report was marked as filed;",
          "Slack connection details, with the webhook address encrypted;",
          "the email domain an admin allows to join."
        ]
      },
      {
        "kind": "p",
        "text": "If you track a bill or follow a legislator before joining a workspace, Kestrel creates a personal workspace named with your first name."
      },
      {
        "kind": "p",
        "text": "**Your activity in Kestrel.** While you are signed in, Kestrel records:"
      },
      {
        "kind": "ul",
        "items": [
          "**Bills you open.** We record the bill, the time, and whether you opened it in a workspace or on the public site. This powers your recent history and shows what changed since your last visit. **Owners, admins, and editors of the workspace can see this history for its members, except client guests.** You can clear your own history.",
          "**When you last looked** at a bill, list, or client folder, so we can mark what is new.",
          "**Workspace changes** in an audit log, including who made the change and when.",
          "**Alerts and requests**, such as alerts sent to you, bill comparisons you requested, and reports you ran."
        ]
      },
      {
        "kind": "p",
        "text": "**Information about people you invite or mention.** When someone invites you, we store your email address, role, any client folder or note attached to the invitation, and who sent it. Your address also stays in the audit log. Workspace members may also enter information about clients, officials, or other people in their notes and activity entries. They are responsible for having the right to do so."
      },
      {
        "kind": "p",
        "text": "**Billing information.** Stripe collects your payment details. We never receive or store your card number. We store your Stripe customer and subscription IDs, plan, billing status, number of seats, and the end of the current billing period. We give Stripe the owner's email address and workspace ID. For invoices, we also give it the billing email address and company name."
      },
      {
        "kind": "p",
        "text": "**Messages to us.** If you email us, we receive your address, your message, and anything you attach."
      },
      {
        "kind": "p",
        "text": "**Technical information.** Cloudflare receives your IP address and ordinary request information, such as your browser type and the page requested, in order to deliver and protect the site. We use IP addresses to limit excessive requests. Kestrel's own code does not save IP addresses in its database, and Cloudflare's own request logs are not turned on for Kestrel."
      },
      {
        "kind": "p",
        "text": "We also keep limited service records, such as daily AI and assistant call counts, failed deliveries, and addresses that bounced or opted out of email."
      }
    ]
  },
  {
    "id": "districts",
    "title": "Finding your districts",
    "blocks": [
      {
        "kind": "p",
        "text": "When you type an address, Kestrel handles it this way:"
      },
      {
        "kind": "ul",
        "items": [
          "After four characters, our server sends what you have typed to Photon, an address search service run by komoot, to get suggestions.",
          "When you submit the address, our server sends it to the US Census Bureau Geocoder.",
          "If the Census Bureau finds nothing, our server tries Nominatim, run by the OpenStreetMap Foundation, and Photon."
        ]
      },
      {
        "kind": "p",
        "text": "These services receive the address from our server, not from your browser, so they do not see your IP address from this request. The address is part of the web request, so their own logs may contain it. Some may process it outside the United States."
      },
      {
        "kind": "p",
        "text": "We never store or log your address. Cloudflare keeps Photon and Nominatim answers for one day under a scrambled key. We save only your state and district numbers in a cookie."
      },
      {
        "kind": "p",
        "text": "If you use your device's location, your browser asks first. We use the location or map pin once to find your districts and do not save it."
      }
    ]
  },
  {
    "id": "ai",
    "title": "AI features",
    "blocks": [
      {
        "kind": "p",
        "text": "**Your own AI key.** You can use a key from Anthropic, OpenAI, Google Gemini, or OpenRouter. The key stays in your browser's storage. When you ask for an answer, it passes through our server to the provider you chose, and we drop it when the call ends. Kestrel never stores or logs your key, never puts it in a web address, and never keeps provider error messages that might repeat it."
      },
      {
        "kind": "p",
        "text": "The provider receives your question, earlier messages needed for context, and the Kestrel data used to answer. **If you ask about a workspace, that can include private workspace content.** The provider handles this information under its own terms and your settings with it. Check them before you send confidential information."
      },
      {
        "kind": "p",
        "text": "**Who can see AI answers.**"
      },
      {
        "kind": "ul",
        "items": [
          "**Saved answer about public data, made with your own key.** Any Kestrel reader, with the provider and model named.",
          "**Answer about workspace data on a Team or Firm plan.** Members allowed to see that data.",
          "**Answer from Chrome's on-device model.** You, unless it is a workspace answer shared with members.",
          "**Ask Kestrel chat.** You."
        ]
      },
      {
        "kind": "p",
        "text": "**Do not put private information in a request that creates a public answer.** Saved answers record the prompt with bill text left out."
      },
      {
        "kind": "p",
        "text": "An answer from Chrome's on-device model is made in your browser and never goes to an outside provider. Unless it is a workspace answer, it is saved in a private cache only you can read."
      },
      {
        "kind": "p",
        "text": "We keep an AI usage log for each person with the task, provider, model, status, time, and token counts. It holds no key and no prompt or answer text. We use it to apply daily limits, which can differ by plan."
      },
      {
        "kind": "p",
        "text": "**Kestrel's own AI work.** Our systems send public bill text and stored summaries to Google's Gemini API to write labeled summaries. We do not send account or workspace information for this work. Kestrel also compares public bill text with a model that runs on our own servers."
      }
    ]
  },
  {
    "id": "saved-chats",
    "title": "Saved chats",
    "blocks": [
      {
        "kind": "p",
        "text": "When you use Ask Kestrel, your questions and answers are saved to your account so they follow you across devices."
      },
      {
        "kind": "ul",
        "items": [
          "**What is saved.** Your question, the final answer, the links it cited, one line per step, the answer's checks, and the provider, model, and mode. Tool results, code the model ran, and handles are not saved. Your API key is never stored. Kestrel reads your saved chats only to run the service for you.",
          "**Where and how long.** Saved chats are stored in Kestrel's database in the United States. Any chat unused for 12 months is deleted. You can delete a single chat in Ask Kestrel, or delete all saved chats on the AI models account page."
        ]
      }
    ]
  },
  {
    "id": "mcp",
    "title": "Connecting an outside assistant",
    "blocks": [
      {
        "kind": "p",
        "text": "You can connect an AI assistant at /mcp using OAuth 2.1 (authorization code with PKCE). You sign in and approve it first. The assistant can read data your account and plan allow. It cannot change anything through this connection. The company that runs it receives the data it reads and handles that data under its own policy."
      },
      {
        "kind": "p",
        "text": "Client guests never get workspace tools."
      },
      {
        "kind": "p",
        "text": "Access tokens expire within an hour. Refresh tokens expire after 30 days. We record connections and removals in the audit log. Cloudflare stores the connection records and daily call counts."
      },
      {
        "kind": "p",
        "text": "Free accounts are limited to 100 calls a day, 20 calls a minute, and 5,000 characters of bill text per call. Paid plans have higher limits. You can remove an assistant on your account page. It may take up to a minute to lose access everywhere."
      }
    ]
  },
  {
    "id": "use",
    "title": "How we use information",
    "blocks": [
      {
        "kind": "p",
        "text": "We use information to:"
      },
      {
        "kind": "ul",
        "items": [
          "show public records and find districts;",
          "sign you in and run your account and workspaces;",
          "save your work and show it to the people you choose;",
          "send alerts, reports, invitations, and service notices;",
          "run AI features and connections you ask for;",
          "take payments and manage plans;",
          "answer your questions and requests;",
          "find and fix problems, prevent abuse, and protect Kestrel and its users;",
          "keep records, settle disputes, and follow the law."
        ]
      },
      {
        "kind": "p",
        "text": "We do not use workspace content for advertising or to train AI models. We do not build advertising profiles."
      }
    ]
  },
  {
    "id": "sharing",
    "title": "Who receives information",
    "blocks": [
      {
        "kind": "p",
        "text": "**People in your workspace.** Members see information according to their role. Client guests see material shared for their client. Notes marked as private to the author are not shown to other members. Workspace owners and admins control membership."
      },
      {
        "kind": "p",
        "text": "**People and services you choose.** Information leaves Kestrel when you send a report, connect Slack, invite someone, use your own AI provider, or connect an assistant. Alert emails and Slack posts can include positions, client names, and workspace names. We cannot control a copy after it is sent."
      },
      {
        "kind": "p",
        "text": "**Companies that help run Kestrel.**"
      },
      {
        "kind": "ul",
        "items": [
          "**Cloudflare.** Hosts and protects the site, stores files, caches answers. Web requests, IP addresses, reports, backups, assistant connections.",
          "**Supabase.** Runs the database and Click's sign-in service. Account and workspace information.",
          "**Microsoft Azure.** Hosts servers for alerts, reports, backups, and public record collection. Account emails and the workspace content needed for that work.",
          "**Stripe.** Processes payments and invoices. Billing details, including card details you give it.",
          "**Resend.** Sends email. Email addresses and message content.",
          "**Slack.** Receives alerts when an admin connects a channel. Alert content.",
          "**Google Gemini API.** Writes Kestrel's own summaries. Public bill text and summaries only.",
          "**US Census Bureau, Photon, Nominatim.** Find an address. Address text, as described under \"Finding your districts\"."
        ]
      },
      {
        "kind": "p",
        "text": "Some work on public records also runs on a server we manage ourselves."
      },
      {
        "kind": "p",
        "text": "These companies may use the information to provide their services to us and as their own legal duties require. The AI provider you choose works with you directly."
      },
      {
        "kind": "p",
        "text": "**Legal and business reasons.** We may share information when we believe it is needed to follow the law, respond to a valid legal demand, protect someone from harm, investigate abuse, or defend legal rights."
      },
      {
        "kind": "p",
        "text": "If Click sells or merges its business, information may pass to the new owner."
      },
      {
        "kind": "p",
        "text": "**We do not sell personal information or share it for targeted advertising.**"
      }
    ]
  },
  {
    "id": "public-records",
    "title": "Public records about people",
    "blocks": [
      {
        "kind": "p",
        "text": "Kestrel shows information that public bodies publish. It can include:"
      },
      {
        "kind": "ul",
        "items": [
          "legislators' names, parties, districts, photos, official contacts, committees, sponsored bills, and votes;",
          "people who sign executive orders and agency staff named in fiscal notes;",
          "lobbyists, their employers, and other people or organizations named in lobbying records;",
          "organizations listed in testimony records."
        ]
      },
      {
        "kind": "p",
        "text": "For testimony, we store individuals only as counts, not by name."
      },
      {
        "kind": "p",
        "text": "This information comes from public records, not from your account. If an official record about you is wrong, ask the body that published it to correct it. Email {CONTACT} too, especially if Kestrel copied it wrongly or matched it to the wrong person. We may keep an accurate public record."
      }
    ]
  },
  {
    "id": "cookies",
    "title": "Cookies and browser storage",
    "blocks": [
      {
        "kind": "p",
        "text": "We use cookies and browser storage to make Kestrel work. We do not use them for ads or analytics."
      },
      {
        "kind": "ul",
        "items": [
          "**sb-...-auth-token and related sign-in cookies.** Keeps you signed in across joinclick.co and its subdomains. Up to 400 days, or until you sign out.",
          "**kestrel_visit.** Tells a reader's browser from a scraper. The same for everyone. 1 year.",
          "**kestrel_districts.** Remembers your state and district numbers. Up to 1 year.",
          "**kestrel_has_districts.** Remembers that you saved districts. Up to 1 year.",
          "**kestrel_ws.** Remembers your current workspace. 1 year.",
          "**kestrel-bill-open.** Remembers how bills open. 1 year.",
          "**kestrel_next.** Returns you to the right page after sign-in. 10 minutes."
        ]
      },
      {
        "kind": "p",
        "text": "Your browser can also store your color theme, layout choices, recently viewed public pages, saved short list, AI settings, and AI key. This information stays on your device, except that your AI key passes through our server when you ask for an answer."
      },
      {
        "kind": "p",
        "text": "Stripe may set its own cookies on its checkout and billing pages. You can clear or block cookies in your browser, but sign-in and saved settings may stop working."
      },
      {
        "kind": "p",
        "text": "Because we do not track you across other sites, Kestrel does not change its behavior when it receives a Do Not Track or Global Privacy Control signal."
      }
    ]
  },
  {
    "id": "retention",
    "title": "How long we keep information",
    "blocks": [
      {
        "kind": "ul",
        "items": [
          "**Street address, device location, or map pin.** Not saved by Kestrel.",
          "**Address search answers.** 1 day.",
          "**Assistant access.** Access tokens up to 1 hour, refresh tokens up to 30 days.",
          "**Invitation link.** Expires after 14 days, though the invitation record can remain.",
          "**Saved Ask Kestrel chat.** Until you delete it, or after 12 months without use.",
          "**Bill viewing history.** Until you clear it or your data is deleted.",
          "**Account, workspace content, reports, alert records, and AI use records.** While the account or workspace is open, unless deleted sooner.",
          "**Billing records.** As long as needed for tax, accounting, and legal reasons.",
          "**Email opt-outs and bounced addresses.** As long as needed to avoid sending unwanted email.",
          "**Public records and public AI answers.** Kept as part of Kestrel's history.",
          "**Nightly workspace backups.** 30 days.",
          "**Database host backups.** 7 days.",
          "**Audit log.** No fixed limit. Entries can remain after an account is deleted."
        ]
      },
      {
        "kind": "p",
        "text": "A workspace moving to the Free plan does not cause us to delete its content."
      },
      {
        "kind": "p",
        "text": "When we approve a deletion request, we remove or disconnect the information we can. We may keep limited information for security, billing, legal duties, disputes, and the audit log. Backup copies expire on the schedule above."
      }
    ]
  },
  {
    "id": "rights",
    "title": "Your choices and rights",
    "blocks": [
      {
        "kind": "p",
        "text": "You can:"
      },
      {
        "kind": "ul",
        "items": [
          "edit your workspace content and profile picture;",
          "clear your bill viewing history and delete saved chats;",
          "turn off an alert in your settings or with the link in the email;",
          "choose a different address or clear your district cookie;",
          "remove your AI key or an assistant connection;",
          "email {CONTACT} to ask to see, correct, export, or delete your information."
        ]
      },
      {
        "kind": "p",
        "text": "Deleting your Click account does not automatically delete your Kestrel information. Please email us about both."
      },
      {
        "kind": "p",
        "text": "**How requests work.** We may need to confirm that you own the account. We handle requests by hand."
      },
      {
        "kind": "p",
        "text": "**State privacy laws.** Your state may give you more rights, including rights to know, correct, delete, receive a copy of, or limit certain uses of your information. These rights depend on where you live and whether the law applies to us."
      }
    ]
  },
  {
    "id": "security",
    "title": "Security",
    "blocks": [
      {
        "kind": "p",
        "text": "We protect information in several ways:"
      },
      {
        "kind": "ul",
        "items": [
          "The database separates each workspace, and the app checks access again.",
          "Connections to the site are encrypted.",
          "Slack webhook addresses are encrypted, and invitation tokens are stored only in scrambled form.",
          "We do not store AI keys or card numbers.",
          "Only Stripe's signed messages can change a workspace's plan.",
          "Test copies of Kestrel cannot send real email, post to Slack, or make charges.",
          "Backups are kept in private storage."
        ]
      },
      {
        "kind": "p",
        "text": "No system is perfectly secure. Use a strong password, choose workspace roles carefully, and tell us right away about a problem at {CONTACT}. If a breach affects your information, we will notify you as the law requires."
      }
    ]
  },
  {
    "id": "email",
    "title": "Email from Kestrel",
    "blocks": [
      {
        "kind": "p",
        "text": "We send alerts and reports you set up, invitations, and messages about your account, security, billing, or these policies. You can turn off an alert from its email. You may still receive messages needed to run your account."
      },
      {
        "kind": "p",
        "text": "If we send you marketing or a pilot invitation, you can tell us to stop."
      }
    ]
  },
  {
    "id": "children",
    "title": "Children",
    "blocks": [
      {
        "kind": "p",
        "text": "Kestrel is made for adults doing legislative work. It is not directed to children, and we do not knowingly collect their personal information. If you think a child has given us information, email {CONTACT} and we will delete it."
      }
    ]
  },
  {
    "id": "location",
    "title": "Where information is processed",
    "blocks": [
      {
        "kind": "p",
        "text": "We run Kestrel from the United States, and its main database is in the United States. Cloudflare delivers pages from locations around the world, and other providers may process information in other countries. If you use Kestrel from outside the United States, your information will be sent to and handled in the United States."
      }
    ]
  },
  {
    "id": "changes",
    "title": "Changes to this policy",
    "blocks": [
      {
        "kind": "p",
        "text": "We will post changes here with a new date. We will email account holders about an important change before it takes effect."
      }
    ]
  },
  {
    "id": "contact",
    "title": "Contact",
    "blocks": [
      {
        "kind": "p",
        "text": "Click Platforms LLC"
      },
      {
        "kind": "p",
        "text": "Email: {CONTACT}"
      }
    ]
  }
];

export const TERMS_SECTIONS: LegalSection[] = [
  {
    "id": "agreement",
    "title": "Agreement",
    "blocks": [
      {
        "kind": "p",
        "text": "These terms are a contract between you and Click Platforms LLC (\"Click,\" \"we,\" \"us\"), which owns and runs Kestrel at kestrel.joinclick.co. By creating an account, starting a paid plan, connecting an assistant, or otherwise using Kestrel, you agree to them. If you do not agree, do not use Kestrel."
      },
      {
        "kind": "p",
        "text": "Please read these sections closely: \"Legislative data can be late or wrong,\" \"Alerts and deadlines,\" \"AI features,\" \"Disclaimer of warranties,\" and \"Limits on liability.\" They explain that Kestrel is not an official record, that alerts and AI answers can be late or wrong, and that our liability is limited."
      }
    ]
  },
  {
    "id": "words",
    "title": "Words used in these terms",
    "blocks": [
      {
        "kind": "ul",
        "items": [
          "**Kestrel** or the **service** means the website, workspaces, alerts, reports, embeds, AI features, and assistant connection we offer at kestrel.joinclick.co.",
          "**Public records** means bills, votes, hearings, laws, lobbying filings, and other material published by legislatures and other public bodies.",
          "**Workspace** means a private area in Kestrel where one person or a team tracks bills.",
          "**Customer** means the person or organization that owns a workspace.",
          "**Member** means anyone with a role in a workspace, including a client guest.",
          "**Your content** means what you or your members put into Kestrel. The \"Your content\" section gives examples.",
          "**AI output** means text that an AI model writes in or through Kestrel."
        ]
      }
    ]
  },
  {
    "id": "accounts",
    "title": "Who can use Kestrel",
    "blocks": [
      {
        "kind": "p",
        "text": "**Using Kestrel for an organization.** If you use Kestrel for an employer, client, or other organization, you confirm that you may accept these terms for it. \"You\" then means both you and that organization."
      },
      {
        "kind": "p",
        "text": "**Your account.** You sign in with a Click account, using Google, Apple, or an email address and password. The same sign-in covers joinclick.co and its subdomains, including Click's other app. You agree to:"
      },
      {
        "kind": "ul",
        "items": [
          "give accurate information and keep your email address current, because we send notices there;",
          "keep your sign-in details private and use one account per person;",
          "tell us at {CONTACT} right away if you think someone else has used your account."
        ]
      },
      {
        "kind": "p",
        "text": "You are responsible for what happens under your account, except where our own failure to use reasonable care caused the problem."
      }
    ]
  },
  {
    "id": "service",
    "title": "What Kestrel provides",
    "blocks": [
      {
        "kind": "p",
        "text": "Kestrel collects public records from state legislatures, Congress, and other public sources and makes them easier to search, follow, and compare. The public site is free and needs no account. Accounts and paid plans add tools such as lists, alerts, dashboards, reports, client folders, amendment drafting, lobbying activity logs, and AI features."
      },
      {
        "kind": "p",
        "text": "**Coverage varies.** Legislatures publish different records at different speeds. A feature or type of record that is available for one state may not be available for another."
      },
      {
        "kind": "p",
        "text": "**We depend on others.** Kestrel relies on public sources and outside services that we do not control. They can change, slow down, block access, or stop."
      },
      {
        "kind": "p",
        "text": "**No uptime promise.** We do not promise a level of uptime, support, or data freshness."
      },
      {
        "kind": "p",
        "text": "**Changes.** We may add, change, or remove features. We will tell affected customers before we remove a paid feature they rely on."
      },
      {
        "kind": "p",
        "text": "**Pilots and early features.** We may label a feature as a pilot, beta, or preview. These features may be incomplete and may change or end sooner than others."
      }
    ]
  },
  {
    "id": "plans",
    "title": "Plans, payment, and cancellation",
    "blocks": [
      {
        "kind": "p",
        "text": "**Plans.** Kestrel offers five plans for the 2027 pilot. The plans page shows current prices and limits."
      },
      {
        "kind": "ul",
        "items": [
          "**Free (public plan).** 1 seat, 1 list of up to 25 bills, up to 25 followed legislators, and alerts in the alert bell.",
          "**Advocate.** $25 a month or $250 a year, 1 seat. Adds unlimited lists, instant email alerts, version diff, notes, and CSV export.",
          "**Team.** $100 a month or $1,000 a year, up to 10 seats. Adds a shared workspace with roles, Slack alerts, dashboards, scheduled reports, similar-bill matching, and topic spikes.",
          "**Firm.** $300 a month or $3,000 a year, up to 50 seats. Adds clients, client guest access, client reports, amendment drafting, and the audit log.",
          "**Enterprise.** The Firm plan with 51 seats or more, at a price we agree with you in writing."
        ]
      },
      {
        "kind": "p",
        "text": "**Paying.** Stripe handles card payments, invoices, and the billing portal. By starting a paid plan, you authorize Stripe to charge your payment method for the plan and any taxes that apply. We do not receive or store your card number."
      },
      {
        "kind": "p",
        "text": "**Automatic renewal.** A paid plan renews at the end of each billing period, for the same length of time and at the price then in effect, until you cancel. The checkout page shows the price and billing period before you pay."
      },
      {
        "kind": "p",
        "text": "**Cancelling.** The workspace owner can cancel at any time in the billing portal. The plan stays active until the end of the period already paid for, and then the workspace moves to the Free plan. Cancelling does not delete your content, though paid features stop and Free plan limits apply."
      },
      {
        "kind": "p",
        "text": "**Price changes.** Prices may change. The plans page lists current prices."
      },
      {
        "kind": "p",
        "text": "**Changing plans.** An upgrade or downgrade may change your charge, seats, and features. The checkout page or billing portal shows the change before you confirm it."
      },
      {
        "kind": "p",
        "text": "**Failed payments.** If a payment fails, Stripe will try again. If the balance stays unpaid, the workspace moves to the Free plan."
      },
      {
        "kind": "p",
        "text": "**Invoices.** Invoices are due within 30 days unless we agree to something else in writing."
      },
      {
        "kind": "p",
        "text": "**Refunds.** Payments are not refunded automatically. Email {CONTACT} to ask for one, and we will review it by hand."
      },
      {
        "kind": "p",
        "text": "**Pilot agreements.** If your organization has a signed pilot agreement or order with us, it controls wherever it conflicts with these terms."
      }
    ]
  },
  {
    "id": "workspaces",
    "title": "Workspaces, roles, and organizations",
    "blocks": [
      {
        "kind": "p",
        "text": "**Who controls a workspace.** The customer controls its workspace and the content in it. If you join through an employer or client, that organization can see, change, export, or delete workspace content and can remove your access."
      },
      {
        "kind": "p",
        "text": "**Roles.** Kestrel has five roles: owner, admin, editor, viewer, and client guest. Owners and admins manage members, invitations, and Slack connections; only owners manage billing. Choose roles carefully, because they decide who can see and change your work."
      },
      {
        "kind": "p",
        "text": "**What other members can see.** Members can see shared workspace content that their role allows. Owners, admins, and editors can also see which bills other members opened and when, including bills opened on Kestrel's public pages while signed in. Client guests are not included in that team history. Notes marked as private to the author are not shown to other members."
      },
      {
        "kind": "p",
        "text": "**Invitations.** Invite only people you have a proper reason to contact. An invitation expires after 14 days."
      },
      {
        "kind": "p",
        "text": "**Joining by email domain.** On Team and Firm plans, an admin can let anyone with a verified email address at the organization's domain join as a viewer. The admin must have authority to turn this on. We refuse public email domains."
      },
      {
        "kind": "p",
        "text": "**Client guests.** A customer that invites a client guest is responsible for choosing the right client folder and for having permission to share what is in it."
      },
      {
        "kind": "p",
        "text": "**Activity record.** Kestrel keeps an audit log of workspace changes. It is built so that entries cannot be edited or deleted through the app."
      },
      {
        "kind": "p",
        "text": "**Disputes inside an organization.** If people disagree about who controls a workspace, we may rely on the account, billing, and role records we have. We may limit changes until the dispute is settled."
      }
    ]
  },
  {
    "id": "sharing",
    "title": "Sharing, reports, embeds, and connected services",
    "blocks": [
      {
        "kind": "p",
        "text": "You decide what to send outside your workspace. Before you share a report, connect a Slack channel, invite a client guest, or connect an assistant, check who will be able to see the information."
      },
      {
        "kind": "p",
        "text": "Alert emails and Slack posts can include bill details, your positions, client names, and the workspace name. Once information reaches another person or service, we cannot take it back, and that service's own terms apply."
      },
      {
        "kind": "p",
        "text": "You may place Kestrel's public embeds on your own site if you keep the Kestrel name, the source, and the link in place, and do not suggest that we endorse you."
      },
      {
        "kind": "p",
        "text": "Links such as \"Send to my legislators\" and \"Sign up to testify\" open a legislature's site. Kestrel does not submit anything for you there."
      }
    ]
  },
  {
    "id": "your-content",
    "title": "Your content",
    "blocks": [
      {
        "kind": "p",
        "text": "**You keep ownership.** Your content stays yours. It includes your lists, positions, priorities, notes, text notes on bills, clients, amendment drafts, comments, alert rules, reports, lobbying activity entries, uploaded profile picture, and private AI chats."
      },
      {
        "kind": "p",
        "text": "**Permission to run the service.** You give us permission to host, copy, process, send, and display your content only as needed to run, secure, and support Kestrel, follow your instructions, and meet our legal duties."
      },
      {
        "kind": "p",
        "text": "**No sale and no AI training.** We do not sell or rent your content, use it for advertising, or use it to train AI models."
      },
      {
        "kind": "p",
        "text": "**Your responsibility.** You confirm that you have the right to put your content into Kestrel and share it as you do. Do not add information Kestrel does not need, such as government ID numbers, bank details, passwords, or health records."
      },
      {
        "kind": "p",
        "text": "**Privilege.** Do not assume that storing a document in Kestrel keeps it legally privileged. Ask your lawyer before you add privileged material."
      },
      {
        "kind": "p",
        "text": "**Feedback.** If you send us an idea about Kestrel, we may use it without paying you."
      },
      {
        "kind": "p",
        "text": "**Copyright concerns.** If you believe something on Kestrel infringes your copyright, email {CONTACT} and identify the work and the page."
      }
    ]
  },
  {
    "id": "ip",
    "title": "Our service and public records",
    "blocks": [
      {
        "kind": "p",
        "text": "Click owns Kestrel's software, design, name, and original written material, along with its rights in how Kestrel's data is selected and arranged. We give you a limited right to use Kestrel under these terms while your account or access is active. You may not transfer that right."
      },
      {
        "kind": "p",
        "text": "We do not claim to own public records. You can get them free from the official source, and nothing here limits your right to use them."
      },
      {
        "kind": "p",
        "text": "You may quote, print, and share reasonable parts of Kestrel in your ordinary work, including client reports and news coverage, if you keep source labels that affect meaning. You may keep reports and exports you made while your plan was active."
      }
    ]
  },
  {
    "id": "data-accuracy",
    "title": "Legislative data can be late or wrong",
    "blocks": [
      {
        "kind": "p",
        "text": "**Kestrel is not an official record.** Official sources can be incomplete, delayed, or wrong. Our work can add mistakes, for example when we:"
      },
      {
        "kind": "ul",
        "items": [
          "read text from scanned documents or PDFs;",
          "match a bill, person, committee, or organization across sources;",
          "compare versions of a bill;",
          "work out a bill's stage, a deadline, or a likely match;",
          "estimate figures for a district from Census data."
        ]
      },
      {
        "kind": "p",
        "text": "**Check before you act.** Confirm bill text, status, votes, hearing times, deadlines, and lobbying records with the official source before you testify, advise a client, file something, publish, or make another important decision."
      },
      {
        "kind": "p",
        "text": "**People and organizations.** A record on Kestrel does not show that a person or organization did something wrong. Names may be shared by different people, and filings can be corrected later."
      },
      {
        "kind": "p",
        "text": "**Corrections.** Tell us about mistakes at {CONTACT}. We can fix our own errors. The public body that published a record must correct errors in the original."
      }
    ]
  },
  {
    "id": "alerts",
    "title": "Alerts and deadlines",
    "blocks": [
      {
        "kind": "p",
        "text": "Alerts are a convenience, not a guarantee. An alert can be late, incomplete, or missing because a source changed, an email was filtered, Slack was unavailable, a setting was wrong, or Kestrel failed. We may hold an alert about a vote when member votes do not add up to the reported total."
      },
      {
        "kind": "p",
        "text": "**Do not use Kestrel as your only way to track a hearing, vote, filing date, or legislative deadline.** Keep your own calendar and check the official source."
      }
    ]
  },
  {
    "id": "drafting",
    "title": "Drafting and lobbying activity tools",
    "blocks": [
      {
        "kind": "p",
        "text": "Amendment drafting tools help you prepare text. They do not file an amendment. Check every page, line, and change against the official bill, and follow the legislature's own drafting rules."
      },
      {
        "kind": "p",
        "text": "Lobbying activity tools help you keep notes and prepare information for a report. **Kestrel does not file reports with the Washington Public Disclosure Commission or any other agency.** Marking a report as filed in Kestrel only records what you told us. You are responsible for registration, reporting, deadlines, and accuracy."
      }
    ]
  },
  {
    "id": "ai",
    "title": "AI features",
    "blocks": [
      {
        "kind": "p",
        "text": "**AI can be wrong.** AI output may misstate a bill, leave out something important, or sound more certain than it should. Our automatic checks catch only some mistakes. Read the source before you rely on AI output, and do not treat a vote outlook as a prediction."
      },
      {
        "kind": "p",
        "text": "Saved chats keep your Ask Kestrel questions and answers on your account so they follow you across devices. A chat unused for 12 months is deleted. Your API key is never stored."
      },
      {
        "kind": "p",
        "text": "**Your own AI provider.** You can use your own key for Anthropic, OpenAI, Google Gemini, or OpenRouter. Your request goes to the provider you choose, its terms apply, and it bills you directly. You are responsible for your key and its cost."
      },
      {
        "kind": "p",
        "text": "**Some answers are public.** When you use your own key to create a saved answer about public data, that answer can be stored and shown to other Kestrel readers with the provider and model named. Answers about workspace data are limited to people allowed to see that data. Ask Kestrel chats are private to your account."
      },
      {
        "kind": "p",
        "text": "**On-device model.** If you use Chrome's built-in model, the answer is made on your device. Saved results are private to you."
      },
      {
        "kind": "p",
        "text": "**Kestrel's summaries.** Our own systems use Google's Gemini API to write labeled summaries from public bill text. We do not send your workspace content to Gemini for those summaries."
      },
      {
        "kind": "p",
        "text": "**Actions need your approval.** On paid plans, the assistant can suggest an action, such as adding a bill to a list. The action happens only after you confirm it. Review it first."
      },
      {
        "kind": "p",
        "text": "**Limits.** We set daily limits on AI use, and they can differ by plan. We may also limit use to protect the service."
      },
      {
        "kind": "p",
        "text": "**Your use.** Do not use AI features to deceive people, harass someone, create false evidence, or imitate a real person. Similar questions can produce similar answers, so we do not promise that AI output is unique."
      }
    ]
  },
  {
    "id": "mcp",
    "title": "Connecting an outside assistant",
    "blocks": [
      {
        "kind": "p",
        "text": "You can connect an AI assistant to Kestrel through our MCP server at /mcp. You must sign in and approve the connection. The assistant can then read the data your account and plan allow, but it cannot change it."
      },
      {
        "kind": "p",
        "text": "The company that runs the assistant receives what it reads, and its terms and privacy policy apply. Connect only an assistant you trust, especially if you work with client information. You can remove a connection on your account page. Removal can take up to a minute to take effect everywhere."
      },
      {
        "kind": "p",
        "text": "Each plan has daily and per-minute limits on these requests, and a limit on how much bill text one request can return."
      }
    ]
  },
  {
    "id": "acceptable-use",
    "title": "Rules for using Kestrel",
    "blocks": [
      {
        "kind": "p",
        "text": "You may not:"
      },
      {
        "kind": "ul",
        "items": [
          "break the law or violate someone else's rights;",
          "reach or try to reach an account, workspace, or system you are not allowed to use;",
          "test our security without written permission, or fail to tell us promptly about a security problem you find;",
          "add malware, disrupt Kestrel, or get around rate limits, plan limits, or access controls;",
          "scrape Kestrel or copy large parts of its compiled data, except through a feature or limit that allows it;",
          "resell Kestrel or give outside people access through a shared account;",
          "use private parts of Kestrel to copy the service or build a competing one;",
          "present Kestrel as an official source or suggest that a public body endorses it;",
          "use Kestrel to threaten, harass, discriminate against, or expose private information about someone;",
          "use testimony counts or other data to try to identify a private person;",
          "use lobbying or other public records in a way the law that released them forbids;",
          "use Kestrel to decide whether someone qualifies for credit, insurance, housing, or a job;",
          "send spam or misleading messages;",
          "add content you do not have the right to use."
        ]
      },
      {
        "kind": "p",
        "text": "These rules do not stop you from reporting the news, criticizing us or a public official, doing research within our limits, or using records you obtained from an official source."
      }
    ]
  },
  {
    "id": "no-advice",
    "title": "No professional advice and no government ties",
    "blocks": [
      {
        "kind": "p",
        "text": "Kestrel provides information and software. It does not provide legal, lobbying, tax, financial, or compliance advice, and using it does not create a lawyer-client or lobbyist-client relationship. Ask a qualified professional about your situation."
      },
      {
        "kind": "p",
        "text": "Kestrel is a private service. It is not part of, approved by, or endorsed by a legislature, Congress, or any other public body. Tracking a bill or showing an organization on Kestrel does not mean we support or oppose it."
      }
    ]
  },
  {
    "id": "disclaimers",
    "title": "Disclaimer of warranties",
    "blocks": [
      {
        "kind": "p",
        "text": "**TO THE FULLEST EXTENT THE LAW ALLOWS, KESTREL IS PROVIDED \"AS IS\" AND \"AS AVAILABLE.\" CLICK MAKES NO WARRANTIES, EXPRESS OR IMPLIED, INCLUDING WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE, TITLE, NON-INFRINGEMENT, ACCURACY, COMPLETENESS, OR TIMELINESS. WE DO NOT PROMISE THAT KESTREL, ITS DATA, ITS ALERTS, OR AI OUTPUT WILL BE UNINTERRUPTED, SECURE, OR FREE OF ERRORS.**"
      },
      {
        "kind": "p",
        "text": "Some places do not allow certain warranty limits, so parts of this section may not apply to you."
      }
    ]
  },
  {
    "id": "liability",
    "title": "Limits on liability",
    "blocks": [
      {
        "kind": "p",
        "text": "**TO THE FULLEST EXTENT THE LAW ALLOWS:**"
      },
      {
        "kind": "ul",
        "items": [
          "**CLICK IS NOT LIABLE FOR INDIRECT, INCIDENTAL, SPECIAL, CONSEQUENTIAL, OR PUNITIVE DAMAGES, OR FOR LOST PROFITS, BUSINESS, CLIENTS, GOODWILL, OR DATA. THIS INCLUDES LOSS FROM A LATE OR MISSED ALERT, A MISSED DEADLINE, A WRONG RECORD, WRONG AI OUTPUT, OR WRONG AMENDMENT TEXT.**",
          "**CLICK'S TOTAL LIABILITY FOR ALL CLAIMS ABOUT KESTREL IS LIMITED TO THE AMOUNT YOU PAID US IN THE 12 MONTHS BEFORE THE CLAIM.**"
        ]
      },
      {
        "kind": "p",
        "text": "These limits apply to every kind of legal claim, even if we knew the loss was possible. They do not limit liability that the law does not allow us to limit."
      }
    ]
  },
  {
    "id": "law",
    "title": "Governing law",
    "blocks": [
      {
        "kind": "p",
        "text": "The laws of the State of Washington govern these terms and any dispute about Kestrel, without regard to conflict-of-laws rules."
      }
    ]
  },
  {
    "id": "termination",
    "title": "Suspension and ending service",
    "blocks": [
      {
        "kind": "p",
        "text": "**You can leave at any time.** Cancel a paid plan in the billing portal. To close your Kestrel account, email {CONTACT}. Deleting your Click account does not by itself delete your Kestrel data."
      },
      {
        "kind": "p",
        "text": "**We can suspend or end access** if you seriously or repeatedly break these terms, do not pay, create a security or legal risk, or if the law requires it. We will tell you first when we can."
      },
      {
        "kind": "p",
        "text": "**If we close Kestrel.** We will give notice and a way to export workspace content."
      },
      {
        "kind": "p",
        "text": "**Getting your content.** Email {CONTACT} to ask for an export. We handle these requests by hand. Our Privacy Policy explains what we delete and what remains in backups and audit logs."
      },
      {
        "kind": "p",
        "text": "**What continues.** Sections that should last after your use ends will do so, including those about payment owed, ownership, disclaimers, liability, and governing law."
      }
    ]
  },
  {
    "id": "changes",
    "title": "Changes to these terms",
    "blocks": [
      {
        "kind": "p",
        "text": "We will post changes here with a new date. We will email workspace owners about an important change before it takes effect."
      },
      {
        "kind": "p",
        "text": "Changes apply going forward. If you do not agree, stop using Kestrel and cancel before the change takes effect. Using Kestrel after that date means you accept the new terms."
      }
    ]
  },
  {
    "id": "general",
    "title": "General terms",
    "blocks": [
      {
        "kind": "ul",
        "items": [
          "**Whole agreement.** These terms, the policies they link to, and any signed agreement between us are the full agreement about Kestrel. A signed agreement controls if there is a conflict.",
          "**Notices.** We may send notices to your account email or show them in Kestrel. Send notices to us at {CONTACT}.",
          "**Transfer.** You may not transfer these terms without our written permission. We may transfer them as part of a sale, merger, or reorganization of the business.",
          "**Events outside our control.** Neither side is responsible for a delay caused by events it could not reasonably control. This does not excuse payment already due.",
          "**If part of these terms fails.** If a court cannot enforce one part, the rest still applies.",
          "**No waiver.** Choosing not to enforce a term once does not mean we give it up.",
          "**Relationship.** These terms do not make either side the other's partner, employee, or agent, and they give no rights to anyone else."
        ]
      }
    ]
  },
  {
    "id": "contact",
    "title": "Contact",
    "blocks": [
      {
        "kind": "p",
        "text": "Click Platforms LLC"
      },
      {
        "kind": "p",
        "text": "Email: {CONTACT}"
      }
    ]
  }
];
