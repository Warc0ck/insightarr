import {useLayoutEffect, useRef, useState} from "react";
import {CircleHelp} from "lucide-react";
import {NotificationHelp} from "./Notifications";
import {zone} from "./format";

const topics={
  accounts:"Accounts and permissions",authentication:"External authentication",map:"Service Map",
  modes:"Operating modes and demo",api:"API access and metrics",logs:"Log Files and Diagnostics",
  overview:"Overview and monitoring",queue:"Queue and Download Journey",monitor:"Service monitoring",views:"Saved Views and Favorites",charts:"Timeline and heatmaps",history:"Time ranges and retention",compare:"Compare",
  performance:"Service Performance",reports:"Scheduled Reports",anomalies:"Anomaly detection",configuration:"Configuration History",annotations:"Annotations",
  scheduling:"RSS scheduling",replay:"Schedule Replay",Alerts:"Managing an alert",
  Notifications:"Notification rules",privacy:"Connections and privacy",recovery:"Backups and recovery"
};
type Topic=keyof typeof topics;
function context(page:string,metric?:string,tab?:string):Topic {
  if(page==="Users"||page==="Audit Log"||page==="Subscriptions"||page==="My Account"||page==="Preferences")return "accounts";
  if(page==="Authentication")return "authentication";
  if(page==="Service Map")return "map";
  if(page==="General")return "modes";
  if(page==="API Access")return "api";
  if(page==="Log Files"||page==="Diagnostics")return "logs";
  if(page==="Timeline"||page==="Statistics"&&["tasks","transfers","overlaps","alerts","events"].includes(metric??""))return "charts";
  if(page==="Queue")return "queue";
  if(page==="Monitoring"||page.startsWith("Monitoring/"))return "monitor";
  if(page==="Service Performance")return "anomalies";
  if(page==="Statistics")return metric&&Object.hasOwn(topics,metric)?metric as Topic:"history";
  if(page==="Scheduling")return tab==="Advisor"?"replay":tab==="History"?"configuration":"scheduling";
  if(page==="Alerts"||page==="Notifications")return page;
  if(["Investigate","Timeline","History","Review"].includes(page))return "history";
  if(["General","My Account","Services","Active Sessions","Change Password"].includes(page))return "privacy";
  if(["Backup","Status","Events","Tasks"].includes(page))return "recovery";
  return "overview";
}

function Guide({topic}:{topic:Topic}) {
  switch(topic){
    case "accounts":return <>
      <p>Open Settings → Users → Add User. Start with Viewer and select only the instances the user needs.
        All current and future services also grants access to later additions. Save shows a temporary password once.
        Deliver it privately. It expires in 24 hours and must be changed on first sign-in.</p>
      <p>Open a username to edit access, revoke sessions or disable sign-in. Keep an active local administrator with
        a permanent password. Deleting an account removes personal settings and subscriptions. Service history remains.</p>
      <p>My Account includes Preferences, Subscriptions and Active Sessions. Dismiss removes an occurrence from your personal
        attention list and Journey warnings. Overview still reports missing shared acknowledgements. Acknowledge clears attention for everyone who can see that service. System → Audit Log lists recent
        account and API actions for administrators.</p>
    </>;
    case "authentication":return <>
      <p>Keep a local administrator signed in. Choose Authentik and copy the exact HTTPS callback address.
        In the Authentik administration interface open Applications → Applications → New Application.
        Create an OAuth2/OIDC provider with a confidential client, Authorization Code and a strict redirect URI.
        Bind only the group allowed to sign in.</p>
      <p>Enter the provider address, client ID and client secret. Test the connection and review the default access.
        Test Sign-In checks a real login before enabling it. Check the result in a private window.
        My Account lets a local user link their own provider identity.</p>
      <p>If settings or services change while you edit, choose Review changes. Check the current access,
        continue editing and run Test and Test Sign-In again. Review does not save your draft.</p>
    </>;
    case "map":return <>
      <p>Service Map shows connections between instances. Suggestions require confirmation. Choose the exact pair
        when several instances match. A saved Automatic pair stays on the map without recent observations.
        Check the evidence time before drawing conclusions.</p>
      <p>When a stalled download is the only issue, Acknowledge clears its yellow warning. Dismiss hides the
        neutral label on your card. Both preserve the incident until recovery.</p>
    </>;
    case "modes":return <>
      <p>Monitoring only collects observations and delivers notifications. Open Settings → Scheduling → Advisor to simulate a change.</p>
      <p>Choose Monitoring and scheduling to enable rehearsal and managed control. Switching back suspends dispatch,
        restores each original interval and keeps the saved plan with RSS Off. Check Recovery if a service is unavailable.</p>
      <p>Demo Mode uses its own volume. Choose Demo controls to try a scenario or reset observations. Use a fresh volume for real connections.</p>
    </>;
    case "api":return <>
      <p>Choose Add API Key and grant only the read permissions and instances needed by one integration.
        The Homepage profile reads the status summary. Select Prometheus for metrics and enable the endpoint separately.</p>
      <p>Home Assistant reads summaries, service state and alerts. Choose Home Assistant Extended for
        worker health, RSS details, transfer speeds and active playback counts. Configured service names
        require a separate permission. Protect the history and backups on the Home Assistant server.</p>
      <p>Copy a new key once. Keep it on the client server. Use a replacement before revoking the old key.
        Review restored keys after recovering a backup. A browser session is required for administration.</p>
      <p>If services change when you create a key, choose Review changes. Check the service names and
        selections, then continue editing. Only Save creates a key.</p>
    </>;
    case "logs":return <>
      <p>Open a warning under Status, select View events, expand the event and choose View logs.
        A journal entry can outlive its log file. Check Settings on Log Files to adjust retention or start temporary Debug logging.</p>
      <p>In Diagnostics select the groups you need and review both previews. Download diagnostics saves a local ZIP.
        Check the file before sharing. Technical logs must be downloaded separately.</p>
    </>;
    case "overview":return <>
      <p>Start on Overview. Choose a service card to inspect its latest readings. For several instances
        of the same application, use the configured name in Monitoring. Choose Customize to select Overview panels.</p>
      <p>In Customize, check a panel and use the up and down arrows to change its position. Select Preview to see
        the layout. Cards only hides optional panels. Save changes the order on every device. Cancel discards the draft.
        On phones, active alerts also appear below the cards when Needs Attention is enabled.</p>
      <p>Dismiss hides an alert for you. If it still needs shared acknowledgement, choose View alert
        under Needs Attention. For several alerts, choose View alerts and select one.</p>
      <p>Choose Saved Views to save this page and pin it to Favorites. Use the guide menu for time ranges and chart controls.</p>
      <h3>Investigate an event</h3>
      <p>Monitor opens the relevant service view for an ongoing alert. Choose Health for source checks.</p>
      <p>Open Alerts and choose Investigate. Review related observations and check their source.
        A timing coincidence alone cannot prove cause. Back returns to the previous view.</p>
      <p>Activity → Queue shows downloads. History shows recorded events. Choose Timeline to compare task runs.
        Service Map shows the configured relationships between instances.</p>
    </>;
    case "queue":case "monitor":return <>
      {topic==="monitor"?<p>Check Last successful collection and the connection state on the selected instance.
        Refresh reads the latest stored observations. A failed check can be recent. Current readings expire after
        90 seconds. A dash means no reading. Zero is a measurement. History can remain available.</p>:
        <p>Use Filters to select a service. Item numbers can repeat across instances. Reset clears filters.
        Check Last successful collection in Monitoring before relying on progress. Missing or stale data can
        hide downloads.</p>}
      {topic==="monitor"&&<p>On Radarr, Sonarr and Whisparr, choose Health issues or Health for the source checks.
        Details shows the reason, last observation and suggested checks. Acknowledged and dismissed issues stay
        listed until recovery. The source count and Active alerts can differ.</p>}
      <p>In Journey warnings, Acknowledge clears attention for everyone and Dismiss hides one warning for you.
        Neither changes the transfer or pauses notifications. Open View Journey on its queue row to undo.
        A new occurrence after recovery appears again.</p>
      <h3>Why is a download unmatched?</h3>
      <p>Choose View Journey to expand the row and see any hidden fields. Choose Hide Journey to close it.</p>
      <p>Insightarr needs matching evidence from the manager and download client.
        Check that both instances are enabled and collecting. A missing identifier or an item outside the latest
        sample can leave a gap. An unmatched download alone does not prove a failure.</p>
      <p>Show titles requests names from the source for this tab. Choose Hide titles to conceal them.
        Titles stay out of history and backups. Keep private details out of saved view names.</p>
      <p>Choose Saved Views and Favorites in this guide for reusable filters.</p>
    </>;
    case "views":return <>
      <p>Select a service or a supported filter. Open Saved Views, enter a short label, choose a time range when
        available and check Pin to Favorites. Save keeps this view across your devices and includes it in backups.
        Keep titles, searches and secrets out of the name. Free-text searches and client names are never copied.</p>
      <p>Last night resolves the latest completed 00:00–08:00 night each time. Fixed window keeps the displayed boundaries.
        A time lock takes priority until Return to Live. Use the arrows in Saved Views to move favorites.
        Unpin keeps the view. Remove asks for confirmation. A renamed instance keeps its views. A removed instance
        has no results. Reset the filter or go back to Overview.</p>
      <p>On a phone, open Menu → Favorites. In Queue, use Filters to narrow the list and choose View Journey for
        the selected download. Open next to a service opens its own application in a separate tab. Use Back and Forward
        to return from a run or an alert.</p>
    </>;
    case "charts":return <>
      <p>On narrow screens, choose Show details in Recent runs to see the rest of the row.</p>
      <p>In Activity → Timeline, choose a period and services. Tap the track for the nearest run.
        Use Previous run and Next run for close events, or move with the arrow keys. Press Enter to inspect.
        Close details or press Escape to return focus. Open run shows the selected interval. Investigate shows evidence.</p>
      <p>Zoom in for a closer view. Select time and adjust Start and End to lock a selection.
        Planned backup windows and forecasts describe possible activity. Check Collection gaps before interpreting
        observed overlaps. The Now marker uses the server clock.</p>
      <p>Select an hour to filter the summary and breakdown while keeping the full heatmap. The first and last
        hours include only time inside the original period. Select the same cell again or use Clear selection to return.
        Use left and right for hours, up and down for days, Home and End for the first and last cells.
        Enter or Space selects an hour. Escape clears it. On a phone, hours wrap below each date.
        Missing observations cannot confirm zero activity.</p>
      <p>Lock time range keeps boundaries across historical pages in this tab. Choose Return to Live to release it.</p>
    </>;
    case "history":return <>
      <p>Lock time range keeps the same window in Monitoring, Activity, Timeline, Alerts and Statistics after reload.
        Previous window and Next window move by the elapsed duration. Return to Live, sign-out or closing the tab releases it.
        Collection continues. Queues, playback, schedules and current status are live only.</p>
      <p>Open Activity → History, Timeline or a historical Statistics view. Choose a rolling period,
        Today, Yesterday, Last night or Custom. Choose Edit boundaries to start from a preset, then Apply range.
        Each window can cover up to 31 days.</p>
      <p>History uses a snapshot so you can inspect a trend or filter a table while live status updates.
        Choose Refresh to load new evidence and recalculate rolling periods. Custom boundaries stay fixed.</p>
      <p>Times use {zone}. The start is included and the end excluded. Compare UTC offsets and elapsed
        time when the clocks change. Choose unambiguous times on either side of a skipped or repeated hour.
        Heatmaps combine both occurrences of a repeated hour. Live fields continue to show current status.</p>
      <h3>Retention</h3>
      <ul>
        <li>31 days of transfer samples and counters, minute coverage and detailed performance data.</li>
        <li>90 days of tasks, events, closed incidents and hourly summaries.</li>
        <li>365 days of daily summaries and redacted configuration changes.</li>
        <li>Annotations stay until deleted.</li>
      </ul>
      <p>Expand Collection coverage to check for missing minutes. Collection can miss short activity.
        Counter resets interrupt transfer totals. Older reports cannot recreate missing data.</p>
    </>;
    case "reports":return <>
      <p>Open Statistics → Reports to read a summary without sending it. Select a template, choose services and
        sections, then choose Generate report. Create schedule carries these selections into a new draft.
        Return to Live before scheduling a locked historical range.</p>
      <p>Save opens the report in Scheduled Reports on this page. Select a report name to edit its schedule.
        Settings → Notifications shows the same schedules and deliveries.</p>
      <h3>Choose a recipient</h3>
      <p>In Settings → Notifications, save a destination and choose Add Report. A destination can receive alerts,
        recoveries and several independent reports. Choose Selected services to narrow the destination’s scope.
        Clear removed services manually. Only destinations with Anomaly alerts receive anomalies.</p>
      <h3>Period and coverage</h3>
      <p>Last night uses the latest completed 00:00–08:00 window. Custom periods can cross midnight.
        Previous period uses the preceding window. Same period last week shifts the comparison back one week.
        The start is included and the end is excluded. Exclude maintenance windows also removes matching
        times from the comparison.</p>
      <p>Check both coverage figures and excluded samples. No data and Insufficient history mean reliable readings
        are missing. Detailed checks and transfer counters last 31 days. A 30-day comparison can be incomplete.
        Online now and open incidents describe conditions at generation time.</p>
      <h3>Preview before sending</h3>
      <p>Preview report shows stored observations. Preview schedule shows upcoming deliveries and quiet-hour
        delays in {zone}. Skipped clock times move to the next valid minute. Repeated times run once.
        A delay keeps the original period. Neither preview saves or sends anything.</p>
      <p>Send test report shares real summary data with the selected destination after confirmation.
        Save applies the draft. Cancel discards it. Keep private information out of names.
        Reports omit media titles, annotation text and private notes.</p>
      <h3>Delivery and recovery</h3>
      <p>Open a report row to edit, duplicate or disable it. Review Report deliveries before sending a test.
        Accepted means provider acceptance. Delivery unknown means the request may have arrived.
        After a restart, only the latest missed report is eligible for up to six hours or 24 hours for weekly reports.
        The original 08:00 daily shortcut keeps its one-hour window until customized.</p>
      <p>Back up the database with its matching key before changing versions. Check pending deliveries before restoring it.
        Signed-in clients can read the same windows with GET /api/reports/summary and GET /api/reports/compare.
        Supply start and end in Unix seconds, plus beforeStart and beforeEnd for comparisons.
        Repeat service and section for individual selections. Reading these endpoints cannot schedule a delivery.</p>
    </>;
    case "compare":return <>
      <p>Open Statistics → Compare. Today vs yesterday uses the same local cutoff. Last two nights
        compares completed 00:00–08:00 windows. Last two full weeks compares consecutive seven-day periods ending at midnight.</p>
      <p>Choose Schedule revision for 24 hours on each side of a recorded change. A recent change may still be gathering evidence.
        Use Custom or Edit boundaries to adjust either side, then Apply range. Choose Refresh to update the comparison.</p>
      <h3>Fair comparisons</h3>
      <p>Check coverage, elapsed time and sample counts first. Exclude maintenance windows also removes matching
        intervals in the other period. The saved observations stay intact. Compare rates when demand differs.
        A change from zero has no percentage. A dash means insufficient evidence.</p>
    </>;
    case "performance":return <>
      <p>Open Statistics → Service Performance and choose an instance. Select a trend to compare latency,
        availability, task duration or failed checks. Read exact times and values below the bars.</p>
      <p>On a phone, use Sort by on each set of cards, then choose ASC or DESC to reverse the order.
        On larger screens, select a column heading to sort. Scroll inside the table to see more columns.</p>
      <p>History uses a snapshot. Choose Refresh to update the period and its measurements.</p>
      <p>The median is the middle reading. The 95th percentile (p95) is a value at or below which about 95% of
        measurements fall. Compare both for slow requests that the median may hide.</p>
      <p>Availability uses successful and failed checks. Partial checks and missing minutes remain separate.
        Reported failures only include known task outcomes. An empty period cannot establish downtime. Measurements begin when the collector starts recording them.</p>
      <h3>Anomaly detection</h3>
      <p>Below the history table, select a metric to compare the latest observation with similar measurements
        on that instance. The period picker only changes the history table. Choose Refresh to update both sections.
        For examples and thresholds, choose Anomaly detection in this guide.</p>
    </>;
    case "anomalies":return <>
      <p>Open <strong>Statistics → Service Performance → Anomaly detection</strong>. Select a metric
        for its comparison rule, affected runs or five-minute intervals and related activity.
        Check the observation time first. Activity near a deviation may help explain it but cannot prove a cause.</p>
      <h3>Which observations count?</h3>
      <p>Insightarr checks the previous 7 days, then 30 days if needed. Each instance and task needs at least
        20 comparable observations across at least 3 different days. Where enough readings exist, comparisons
        narrow the sample by size, workload, hour and weekday or day type, in that order. The time zone is {zone}. A material schedule change restarts the
        affected task’s comparison. <strong>Insufficient history</strong> means more evidence is needed.
        <strong> Missing observation</strong> means the current reading cannot be evaluated.</p>
      <h3>Typical range</h3>
      <p>The median is the middle reading. The median absolute deviation (MAD) is the middle distance from that value.
        Multiplying the MAD by 1.4826 gives the scaled MAD. Insightarr uses the largest of 3 times the scaled MAD,
        the minimum change below and, for durations and latency, 25% of the median.
        Reaching the limit in the slower or less successful direction counts as a deviation.</p>
      <ul>
        <li>RSS and import durations increase by at least 5 and 15 seconds respectively.</li>
        <li>Jellyfin library scans and Trickplay take at least 30 and 60 seconds longer respectively.</li>
        <li>API and search latency rise by at least 100 and 500 ms respectively. Prowlarr measures RSS, Manual and Unknown queries separately. Each type requires 10 timed queries per interval.</li>
        <li>Download progress falls by at least 0.1 percentage points per minute (pp/min).</li>
        <li>Success falls by at least 10 percentage points, with at least 10 known outcomes per interval.</li>
      </ul>
      <h3>Warnings and recovery</h3>
      <p>For example, if 20 comparable RSS runs on 3 days each take 20 seconds, the usual range is 15–25 seconds.
        A 25-second run reaches the limit. One slow run cannot open a warning. Three consecutive slow runs of the
        same task on one instance open one <strong>Warning</strong>. Later deviations update it. Continuous measurements
        count separate five-minute intervals. Three consecutive normal observations confirm recovery.
        Missing evidence interrupts the sequence and leaves an open warning unresolved.</p>
      <p>In Alerts, choose <strong>Compare performance</strong> for the last deviation recorded for that incident.
        Fixed thresholds continue to apply. Byparr sends one warning when the same HTTP 408 increment contributes to both conditions.
        Under Settings → Notifications, enable <strong>Anomaly alerts</strong>
        separately on each destination that should include anomalies in alerts, recoveries or daily reports.</p>
    </>;
    case "configuration":return <>
      <p>Open Statistics → Configuration History. Filter by area and select a subject to compare saved values.
        The history keeps selected settings for 365 days. Credentials, addresses and free text stay out of this record.
        Service references use stable identifiers.</p>
      <p>Select an RSS change, then Compare 24 hours before and after. The local clock may move across a
        daylight saving boundary. For dispatch decisions, use Settings → Scheduling → History.</p>
    </>;
    case "annotations":return <>
      <p>Open Statistics → Annotations and choose Add annotation. Enter a title and start time.
        Leave End empty for a point. Choose the affected services or leave them unchecked for a system-wide entry.</p>
      <p>Choose a title to read the note, edit or delete the entry. A change applies on all devices.
        It leaves observed activity, notification rules and RSS decisions intact. Keep secrets and media names out.</p>
      <h3>Mark maintenance</h3>
      <p>In Alerts, choose Manage → Create maintenance window → Add annotation. A weekly window marks
        its first occurrence. Expand Linked annotations in Settings → Notifications to review it.</p>
      <p>Charts, timelines, comparisons and reports show relevant markers. Signed-in users can read
        the encrypted text. External reports include only times and counts within the destination’s scope.</p>
    </>;
    case "scheduling":return <>
      <p>Under Settings → Scheduling, keep native timers enabled. Off leaves control to each service.
        Dry Run records proposed decisions without sending commands or changing intervals.
        Managed requires at least 12 hours of verified rehearsal and fresh checks.</p>
      <p>Unsaved schedule previews the next eight slots. Expand Skipped in the next 24 hours for each service.
        Upcoming slots shows the saved plan. Saving a revised Dry Run restarts its 12-hour review.
        Cancel discards the draft. In History, use Show details on a narrow screen to inspect a decision.</p>
      <p>Blackouts skip Insightarr starts from the start time up to the end time.
        Managed keeps a backup interval equal to the longest allowed gap on a normal local day plus 15 minutes.
        On a clock change day a longer gap can let a service run its own RSS search. The backup interval stays the same.
        A deadline alone cannot prove a command finished.</p>
      <p>If the saved time zone differs from the current zone, review the plan before resuming.
        Check any changed services before discarding a draft with Reload Schedule.</p>
      <p>In Recovery, check the services and choose Restore Native Timers. Verify each original interval.
        Before removal, use Pause Scheduling and verify the restored timers in all affected services.</p>
    </>;
    case "replay":return <>
      <p>Open Settings → Scheduling → Advisor → Schedule Replay. Select a historical period and
        adjust proposed minutes or daily blackouts. For example, 01:55-02:15 skips 01:55 and permits 02:15.
        Add daily backup windows to check conflicts. Choose Run replay.</p>
      <p>Compare actual runs with two simulations. Both plans use the same measured durations per instance and task.
        Typical uses the median and Conservative uses the 95th percentile. A planned backup window cannot prove a backup ran.</p>
      <p>Check Uncertain intervals, coverage and Assumptions. Missing durations can hide conflicts.
        Replay cannot predict timeouts. It leaves settings and Dry Run unchanged and sends no commands.</p>
    </>;
    case "Alerts":case "Notifications":return <NotificationHelp alerts={topic==="Alerts"}/>;
    case "privacy":return <>
      <p>Use Settings → Services → Add Service for each connection. Test keeps your draft. Save applies changes.
        Cancel discards edits. Check Capabilities if a reading is unavailable.</p>
      <p>If another editor saved first, compare Saved and Your draft. Use Refresh saved values if needed.
        Select Keep mine for each change you want to carry over. Continue editing updates the form.
        Test the connection and choose Save when ready. Cancel discards the draft.</p>
      <p>Review your title preference under My Account → Preferences. Show titles and Hide titles change only
        the current tab. Lookups pause while the tab is hidden. Titles come from the connected service
        and stay out of stored history and backups.</p>
      <p>Use the account menu to change your local password or review active sessions.</p>
    </>;
    case "recovery":return <>
      <p>Check System → Status for collection and scheduler health. Review Events for affected services.
        System → Backup shows the latest automatic backup. Choose Back Up Now for an additional snapshot.</p>
      <p>The SQLite snapshot contains encrypted fields but the file itself is not encrypted.
        Protect the whole snapshot, matching /config/secret.key and deployment settings in an encrypted archive.
        Verify integrity and decryption on an isolated copy before restoration.
        Keep only one scheduler connected to the live services.</p>
    </>;
  }
}

function Dialog({initial,close}:{initial:Topic;close:()=>void}) {
  const box=useRef<HTMLDialogElement>(null);
  const title=useRef<HTMLHeadingElement>(null);
  const [topic,select]=useState(initial);
  useLayoutEffect(()=>{
    const dialog=box.current!;
    dialog.showModal();
    title.current?.focus({preventScroll:true});
    return ()=>dialog.close();
  },[]);
  return <dialog ref={box} className="customize-box notify-help history-help" aria-labelledby="guide-title"
    onCancel={event=>{event.preventDefault();close()}}>
    <h2 id="guide-title" tabIndex={-1} ref={title}>Help · {topics[topic]}</h2>
    <div className="stat-controls">
      <label>Offline guide · 1.0.1<select value={topic} onChange={event=>select(event.target.value as Topic)}>
        {Object.entries(topics).map(([key,title])=><option key={key} value={key}>{title}</option>)}
      </select></label>
    </div>
    <div aria-live="polite"><Guide topic={topic}/></div>
    <button type="button" onClick={close}>Close</button>
  </dialog>;
}

export function HistoryHelp({page,metric,tab}:{page:string;metric?:string;tab?:string}) {
  const [open,show]=useState(false);
  return <>
    <button className="customize-button" aria-haspopup="dialog" onClick={()=>show(true)}>
      <CircleHelp aria-hidden="true"/> Help
    </button>
    {open&&<Dialog initial={context(page,metric,tab)} close={()=>show(false)}/>}
  </>;
}
