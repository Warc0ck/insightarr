# Changelog

## 1.0.1 · Alert Visibility and Acknowledgement

- Find dismissed alerts that still need a shared acknowledgement in **Overview → Needs Attention**. Open the exact incident without changing your saved filters.
- Count shared acknowledgements and personal dismissals independently in **Service health**.
- Read `needsAttention` from `GET /api/v1/status` with an existing status key. Both [Homepage examples](docs/homepage.md) list the available mappings. The existing alert totals and RSS indicator retain their meanings.

## 1.0.0 · Stable release

- Build the server and dashboard from the source checkout. Follow [installation](docs/installation.md), [upgrade and rollback](docs/maintenance.md) and [validation](CONTRIBUTING.md).
- Run portable RSS regression tests with synthetic timing evidence. Normal activation still requires a successful 12-hour Dry Run and fresh checks. [Clock changes](docs/rss-scheduling.md) can allow a native start during a longer interval.
- The database schema, API v1 and existing grants are unchanged from 0.9.3. The Home Assistant integration has its own version.

Local validation covered 457 server tests on Linux arm64, six browser suites in Chromium and WebKit, an upgrade from 0.9.3 and a return to the previous version. The tests used disposable data and emulated screens. Physical device checks are separate.

## 0.9.3 · Alert Management and Health Visibility · 2026-12-28

- Open the affected check from **Monitor** and review source health in [Monitoring](docs/service-monitoring.md), including acknowledged and dismissed issues.
- Handle stalled downloads individually in [Queue](docs/activity.md). Review progress and suggested checks before expanding technical evidence.
- Separate shared acknowledgement, personal dismissal and notification pauses. Read [alert controls](docs/notifications.md) before upgrading.
- Compare current scheduling with 24-hour reliability using the [read API](docs/api.md). Home Assistant cards have a separate release cycle.

## 0.9.2 · Reliability, Access and Data Integrity · 2026-12-27

- Review [personal subscriptions](docs/users.md) again after a destination changes recipient. Existing selections are cleared. Disabled destinations hold pending deliveries.
- Distinguish restricted counts from zero, detect partial collection and verify the original Jellyfin server before combining observations.
- Check [RSS scheduling](docs/rss-scheduling.md) for missing identities, ambiguous targets, changed time zones and potential native starts on clock-change days. Existing backup intervals stay in place.
- Recheck administrative access after connection probes. Review outdated grants and schedule drafts before saving. Use keyboard navigation on narrow screens and pause title requests on hidden tabs.
- Keep concurrent [backup files](docs/backup-restore.md) separate. Protect both the database and its matching key.

## 0.9.1 · Usability and Recovery · 2026-12-27

- Compare saved values with your draft after a concurrent edit. Keep selected fields and save separately. Use the [connection checks](docs/configuration.md) to diagnose authentication and network failures.
- Preview [RSS changes](docs/rss-scheduling.md#preview-an-edit), skipped times, proposed backup intervals and the effect on Dry Run before saving.
- Use **View Journey** in [Queue](docs/activity.md) and open row details in Recent runs and Decision history on narrow screens. Find offline Help for unmatched downloads, freshness and title privacy in Queue and Monitoring.
- Try the [offline restore rehearsal](docs/backup-restore.md) and review [REST migration](docs/home-assistant.md) before first setup. The Home Assistant integration is versioned separately.

## 0.8.3 · Documentation and Wiki · 2026-12-27

- Follow the [quick start](README.md#quick-start) to the [first connection](docs/getting-started.md). Use the [task index](docs/index.md) for daily use, administration, recovery and integrations.
- Generate a local Wiki preview from one set of guides and synthetic examples. See [maintainer instructions](docs/documentation.md).
- Distinguish delayed Marketplace images, update discovery and [missing Home Assistant cards](docs/home-assistant.md#safari-shows-only-manual).
- Include the [MIT License](LICENSE). This documentation release leaves the application, image, database and Compose configuration at 0.8.2. No server update is required.

## 0.8.2 · Home Assistant Integration · 2026-12-27

- Set up [REST sensors or a custom integration](docs/home-assistant.md) with a dedicated read key. Includes dashboard and outage examples.
- Choose **Home Assistant Extended** for live measurements and scheduling. Configured service names require a separate permission. Existing keys keep their grants.
- See the remaining time during [Authentik and OpenID Connect setup](docs/authentik.md#4-test-and-enable). The five-minute window covers verification and saving. Retry an expired test without retyping the form.

## 0.8.1 · User Management · 2026-12-27

- Add [accounts, roles, service scopes, personal settings and subscriptions](docs/users.md). The migrated administrator signs in as `admin` with the existing password. Review sessions and the administrator audit log.
- Connect [Authentik or OpenID Connect](docs/authentik.md) with a tested setup wizard, approval, explicit linking, optional group mapping and signed back-channel logout.
- Separate personal dismissals from shared acknowledgement and API credentials. Hide mixed observations and totals outside a grant. Keep personal preferences out of new configuration history entries.
- Review [Service Map](docs/incident-analysis.md#read-the-service-map) suggestions, keep saved automatic pairs without observations and clear acknowledged stalled warnings. Remove the redundant header gear. **Settings → Services**, **Add Service** and **Customize** remain available.

## 0.8.0 · Release Preparation · 2026-12-26

- Select an operating mode at setup. An existing installation keeps its scheduling capability. Return to monitoring with verified native timer restoration.
- Explore seven simulated services in an isolated demo with a 30-day history and resettable scenarios.
- Follow event references into the administrator log viewer. Preview a selectable local diagnostic bundle.
- Grant revocable, scoped read access for API v1, optional Prometheus metrics and compact or detailed Homepage widgets.
- Review [installation](docs/installation.md), [compatibility](docs/compatibility.md), [recovery](docs/backup-restore.md) and [removal](docs/uninstallation.md) before upgrading.

## 0.7.1 · Service Performance

Improved tablet tables and sortable phone cards. Selecting an hour filters the five statistics heatmaps.
