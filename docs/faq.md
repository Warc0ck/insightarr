# Frequently asked questions

## Can I try Insightarr without credentials?

[Demo Mode](demo-mode.md) simulates seven services without upstream keys. Create a local administrator on a separate new volume. Use a fresh installation for live services.

## Does the browser have to stay open?

No. The collector runs in the container. A disconnected browser can miss updates while history continues to build. Check the [collector heartbeat and coverage](reliability.md) after reconnecting.

## Why did Test work when the dashboard is empty?

**Test** checks a draft. Choose **Save**, verify that collection is enabled, then check the first successful background collection. A missing measurement can indicate an unsupported feature or limited access. Review [capabilities](configuration.md#check-saved-connections).

## Can I monitor two copies of the same application?

Yes. [Name each instance separately](service-monitoring.md#compare-two-sonarr-instances). Filter by the instance before comparing queue IDs, events or task durations.

## Can Insightarr change my services?

Monitoring only reads upstream services. Configured messages and reports can still leave Insightarr. [Managed RSS](rss-scheduling.md) can change timers and start searches in the selected managers. Dry Run simulates decisions. Before removal, [restore and verify every timer](uninstallation.md).

## Why is a title missing?

Verify account permission, the current page’s [title preference](security.md#navigation-and-privacy) and whether the source still has a matching record. Stored observations contain no title to recover.

## Can I copy the SQLite file to a new host?

Use a [verified snapshot and its matching key](backup-restore.md). Test with outbound access blocked. Check restored permissions, pending deliveries and schedules before reconnecting a single instance.

## Which version do I update for dashboard cards?

The [Home Assistant integration](home-assistant.md#add-a-dashboard-card) supplies cards from client 0.9.0. Server 0.8.2 supports that client. The documentation revision has its own number.
