/**
 * AIO daily digest for a Rev Intel demo: each rep's deals, proposals, contracts, projects and accounts that need
 * attention, as one HTML email per rep, sent to a recipient (the presenter) every morning.
 * Deployed and scheduled by `python3 -m revintel <demo> digest --apply`. The alert rules match the Account
 * Lifecycle dashboard (revintel/lifecycle.py): proposal out 90+ days, contract unsigned 60+ days, account untouched
 * 90+ days, project starting soon, contract expiring within 12 months.
 * Records are the demo's own: Demo_External_ID__c starts with the prefix (queried dynamically, so the class compiles
 * in any org).
 */
public with sharing class AIO_Lifecycle_Digest implements Schedulable {
    public static final String TODAY_SECTION = 'Needs you today';
    public static final String WEEK_SECTION = 'This week';
    public static final String NEXT_SECTION = 'The next two weeks';
    public static final String RADAR_PROJECTS = 'Projects starting in 30 days';
    public static final String RADAR_RENEWALS = 'Contracts expiring in 12 months';

    public String prefix;
    public Id recipientId;
    public List<Id> repIds;
    public String dashboardId;
    public List<String> toAddresses;   // when set, the emails go to these addresses instead of the recipient's user email

    public AIO_Lifecycle_Digest(String prefix, Id recipientId, List<Id> repIds, String dashboardId) {
        this(prefix, recipientId, repIds, dashboardId, null);
    }

    public AIO_Lifecycle_Digest(String prefix, Id recipientId, List<Id> repIds, String dashboardId, List<String> toAddresses) {
        this.prefix = prefix;
        this.recipientId = recipientId;
        this.repIds = repIds == null ? new List<Id>() : repIds;
        this.dashboardId = dashboardId;
        this.toAddresses = toAddresses == null ? new List<String>() : toAddresses;
    }

    public static final Integer MAX_RETRIES = 2;
    public static final Integer RETRY_MINUTES = 20;
    public Integer attempt = 0;   // 0 on the daily job; 1..MAX_RETRIES on the one-off retries it schedules

    /** A run that fails (e.g. the org is read-only during maintenance) emails the error to the recipient's user
     *  record and tries again in RETRY_MINUTES, up to MAX_RETRIES times. */
    public void execute(SchedulableContext sc) {
        try {
            send();
        } catch (Exception e) {
            String retry = scheduleRetry();
            notifyFailure(e, retry);
        }
    }

    public String retryJobName() {
        return 'AIO Digest ' + prefix + ' retry ' + (attempt + 1);
    }

    private String scheduleRetry() {
        if (attempt >= MAX_RETRIES) return null;
        try {
            AIO_Lifecycle_Digest next = new AIO_Lifecycle_Digest(prefix, recipientId, repIds, dashboardId, toAddresses);
            next.attempt = attempt + 1;
            Datetime t = Datetime.now().addMinutes(RETRY_MINUTES);   // format() is in the running user's time zone
            System.schedule(retryJobName() + ' ' + t.format('HHmm'), t.format('0 m H d M \'?\' yyyy'), next);
            return t.format('h:mm a');
        } catch (Exception e) {
            return null;
        }
    }

    private void notifyFailure(Exception e, String retryAt) {
        try {
            Messaging.SingleEmailMessage m = new Messaging.SingleEmailMessage();
            m.setTargetObjectId(recipientId);   // the user's own email: works even if the daily limit is used up
            m.setSaveAsActivity(false);
            m.setSenderDisplayName('Revenue Intelligence');
            m.setSubject('AIO digest ' + prefix + ' failed' + (retryAt == null ? '' : ': retrying at ' + retryAt));
            m.setPlainTextBody('The daily digest did not send.\n\n' + e.getTypeName() + ': ' + e.getMessage() + '\n'
                + e.getStackTraceString() + '\n\n' + (retryAt == null ? 'No more retries. Send it by hand: '
                + 'python3 -m revintel <demo> digest --send' : 'It will try again at ' + retryAt + '.'));
            Messaging.sendEmail(new List<Messaging.SingleEmailMessage>{ m });
        } catch (Exception ignored) {
        }
    }

    public class Item implements Comparable {
        public String section;
        public String kind;
        public String title;
        public String detail;
        public Id recordId;
        public String account;
        public Date due;

        public Item(String section, String kind, String title, String detail, Id recordId, String account, Date due) {
            this.section = section;
            this.kind = kind;
            this.title = title;
            this.detail = detail;
            this.recordId = recordId;
            this.account = account;
            this.due = due;
        }

        public Integer compareTo(Object other) {
            Date a = due == null ? Date.newInstance(1900, 1, 1) : due;
            Date b = ((Item) other).due == null ? Date.newInstance(1900, 1, 1) : ((Item) other).due;
            return a < b ? -1 : (a > b ? 1 : 0);
        }
    }

    public class Digest {
        public Id ownerId;
        public List<Item> items = new List<Item>();
        public Map<String, Integer> radar = new Map<String, Integer>{ RADAR_PROJECTS => 0, RADAR_RENEWALS => 0 };
    }

    private Map<Id, Digest> digests = new Map<Id, Digest>();

    private Digest digestFor(Id ownerId) {
        if (!digests.containsKey(ownerId)) {
            Digest d = new Digest();
            d.ownerId = ownerId;
            digests.put(ownerId, d);
        }
        return digests.get(ownerId);
    }

    private void add(Id ownerId, Item item) {
        if (ownerId != null && item.section != null) {
            digestFor(ownerId).items.add(item);
        }
    }

    private static String section(Date due, Date today) {
        if (due == null) return null;
        if (due < today) return TODAY_SECTION;
        if (due <= today.addDays(7)) return WEEK_SECTION;
        if (due <= today.addDays(21)) return NEXT_SECTION;
        return null;
    }

    private static String money(Decimal amount) {
        return amount == null ? '' : '$' + amount.setScale(0).format();
    }

    /** Every rep's items for the given day (rep = the account's open-deal owner, else the record's owner). */
    public Map<Id, Digest> collect(Date today) {
        digests = new Map<Id, Digest>();
        String oppPattern = prefix + '-%';
        String lcPattern = prefix + '-LC-%';
        Map<Id, Id> repOf = new Map<Id, Id>();
        Map<Id, String> accountName = new Map<Id, String>();

        List<Opportunity> opps = (List<Opportunity>) Database.query(
            'SELECT Id, Name, AccountId, Account.Name, OwnerId, StageName, CloseDate, Amount FROM Opportunity ' +
            'WHERE IsClosed = false AND Demo_External_ID__c LIKE :oppPattern ORDER BY CloseDate DESC');
        for (Opportunity o : opps) {
            if (o.AccountId != null && !repOf.containsKey(o.AccountId)) {
                repOf.put(o.AccountId, o.OwnerId);
                accountName.put(o.AccountId, o.Account.Name);
            }
            String detail = o.StageName + ' · ' + money(o.Amount);
            if (o.CloseDate < today) {
                add(o.OwnerId, new Item(TODAY_SECTION, 'Deal past its close date', o.Name, detail, o.Id, o.Account.Name, o.CloseDate));
            } else {
                add(o.OwnerId, new Item(section(o.CloseDate, today), 'Deal closes', o.Name, detail, o.Id, o.Account.Name, o.CloseDate));
            }
        }

        for (Quote q : (List<Quote>) Database.query(
                'SELECT Id, Name, Status, CreatedDate, ExpirationDate, OwnerId, Opportunity.AccountId, Opportunity.Account.Name, ' +
                'Opportunity.Amount FROM Quote WHERE Demo_External_ID__c LIKE :lcPattern')) {
            if (q.Status != 'Presented') continue;
            Id acct = q.Opportunity.AccountId;
            Id rep = repOf.containsKey(acct) ? repOf.get(acct) : q.OwnerId;
            Integer out = q.CreatedDate.date().daysBetween(today);
            if (out > 90) {
                add(rep, new Item(TODAY_SECTION, 'Proposal out ' + out + ' days', q.Name, 'Sent ' + q.CreatedDate.date().format() +
                    ' · ' + money(q.Opportunity.Amount), q.Id, q.Opportunity.Account.Name, q.CreatedDate.date()));
            } else if (q.ExpirationDate != null && q.ExpirationDate >= today) {
                add(rep, new Item(section(q.ExpirationDate, today), 'Proposal expires', q.Name, money(q.Opportunity.Amount),
                    q.Id, q.Opportunity.Account.Name, q.ExpirationDate));
            }
        }

        for (Contract c : (List<Contract>) Database.query(
                'SELECT Id, ContractNumber, Status, CreatedDate, EndDate, OwnerId, AccountId, Account.Name FROM Contract ' +
                'WHERE Demo_External_ID__c LIKE :lcPattern')) {
            Id rep = repOf.containsKey(c.AccountId) ? repOf.get(c.AccountId) : c.OwnerId;
            String title = 'Contract ' + c.ContractNumber;
            if (c.Status == 'Awaiting Signature') {
                Integer waiting = c.CreatedDate.date().daysBetween(today);
                if (waiting > 60) {
                    add(rep, new Item(TODAY_SECTION, 'Contract unsigned ' + waiting + ' days', title, 'Sent ' + c.CreatedDate.date().format(),
                        c.Id, c.Account.Name, c.CreatedDate.date()));
                }
            } else if (c.Status == 'Activated' && c.EndDate != null && c.EndDate >= today && c.EndDate <= today.addDays(365)) {
                digestFor(rep).radar.put(RADAR_RENEWALS, digestFor(rep).radar.get(RADAR_RENEWALS) + 1);
                add(rep, new Item(section(c.EndDate, today), 'Contract ends', title, 'Renewal due', c.Id, c.Account.Name, c.EndDate));
            }
        }

        for (WorkOrder w : (List<WorkOrder>) Database.query(
                'SELECT Id, WorkOrderNumber, Subject, Status, StartDate, OwnerId, AccountId, Account.Name FROM WorkOrder ' +
                'WHERE Demo_External_ID__c LIKE :lcPattern AND Status IN (\'New\', \'Scheduled\')')) {
            if (w.StartDate == null) continue;
            Date start = w.StartDate.date();
            if (start < today || start > today.addDays(30)) continue;
            Id rep = repOf.containsKey(w.AccountId) ? repOf.get(w.AccountId) : w.OwnerId;
            digestFor(rep).radar.put(RADAR_PROJECTS, digestFor(rep).radar.get(RADAR_PROJECTS) + 1);
            add(rep, new Item(section(start, today), 'Project starts', w.Subject == null ? w.WorkOrderNumber : w.Subject,
                w.Status + ' · crews and materials', w.Id, w.Account.Name, start));
        }

        Set<Id> accountIds = repOf.keySet();
        for (Account a : (List<Account>) Database.query('SELECT Id, Name, LastActivityDate FROM Account WHERE Id IN :accountIds')) {
            if (a.LastActivityDate == null || a.LastActivityDate.daysBetween(today) >= 90) {
                String detail = a.LastActivityDate == null ? 'No activity logged' : 'Last activity ' + a.LastActivityDate.format();
                add(repOf.get(a.Id), new Item(TODAY_SECTION, 'Account untouched 90+ days', a.Name, detail, a.Id, a.Name, a.LastActivityDate));
            }
        }

        if (!repIds.isEmpty()) {
            Set<Id> keep = new Set<Id>(repIds);
            for (Id ownerId : new List<Id>(digests.keySet())) {
                if (!keep.contains(ownerId)) digests.remove(ownerId);
            }
        }
        return digests;
    }

    /** Sends today's digests; returns how many emails went out. */
    public Integer send() {
        Date today = Date.today();
        Map<Id, Digest> byRep = collect(today);
        Map<Id, User> users = new Map<Id, User>([SELECT Id, Name, FirstName FROM User WHERE Id IN :byRep.keySet()]);
        List<Messaging.SingleEmailMessage> mails = new List<Messaging.SingleEmailMessage>();
        for (Digest d : byRep.values()) {
            if (d.items.isEmpty()) continue;
            User u = users.get(d.ownerId);
            Messaging.SingleEmailMessage m = new Messaging.SingleEmailMessage();
            if (toAddresses.isEmpty()) {
                m.setTargetObjectId(recipientId);   // the user's own email: no daily email limit
            } else {
                m.setToAddresses(toAddresses);      // counts against the org's daily single-email limit
            }
            m.setSaveAsActivity(false);
            m.setSenderDisplayName('Revenue Intelligence');
            m.setSubject(subject(u, d));
            m.setHtmlBody(html(u, d, today));
            mails.add(m);
        }
        if (!mails.isEmpty()) Messaging.sendEmail(mails);
        return mails.size();
    }

    private Integer count(Digest d, String sectionName) {
        Integer n = 0;
        for (Item i : d.items) if (i.section == sectionName) n++;
        return n;
    }

    public String subject(User u, Digest d) {
        return (u == null ? 'Your' : u.Name + ':') + ' daily digest · ' + count(d, TODAY_SECTION) + ' need you today, ' +
            count(d, WEEK_SECTION) + ' this week';
    }

    public String html(User u, Digest d, Date today) {
        String base = URL.getOrgDomainUrl().toExternalForm();
        String first = u == null ? 'there' : (u.FirstName == null ? u.Name : u.FirstName);
        String day = Datetime.newInstance(today, Time.newInstance(12, 0, 0, 0)).format('EEEE, MMMM d');
        String h = '<div style="font-family:Arial,Helvetica,sans-serif;max-width:720px;color:#181818">' +
            '<div style="background:#032D60;color:#ffffff;padding:20px 24px;border-radius:6px 6px 0 0">' +
            '<div style="font-size:12px;opacity:0.8">Daily digest · ' + day + '</div>' +
            '<div style="font-size:22px;font-weight:bold;margin-top:4px">Good morning, ' + first.escapeHtml4() + '</div>' +
            '<div style="font-size:14px;margin-top:6px">' + count(d, TODAY_SECTION) + ' need you today · ' +
            count(d, WEEK_SECTION) + ' this week · ' + count(d, NEXT_SECTION) + ' in the next two weeks</div></div>' +
            '<div style="border:1px solid #E5E5E5;border-top:none;padding:8px 24px 20px;border-radius:0 0 6px 6px">';
        Map<String, String> colour = new Map<String, String>{ TODAY_SECTION => '#BA0517', WEEK_SECTION => '#A96404', NEXT_SECTION => '#0B5CAB' };
        for (String s : new List<String>{ TODAY_SECTION, WEEK_SECTION, NEXT_SECTION }) {
            List<Item> rows = new List<Item>();
            for (Item i : d.items) if (i.section == s) rows.add(i);
            if (rows.isEmpty()) continue;
            rows.sort();
            h += '<h3 style="font-size:15px;color:' + colour.get(s) + ';border-bottom:2px solid ' + colour.get(s) +
                ';padding-bottom:4px;margin:20px 0 8px">' + s + ' (' + rows.size() + ')</h3><table style="width:100%;border-collapse:collapse;font-size:13px">';
            for (Item i : rows) {
                String dueText = i.due == null ? '' : Datetime.newInstance(i.due, Time.newInstance(12, 0, 0, 0)).format('MMM d');
                h += '<tr><td style="padding:6px 8px 6px 0;vertical-align:top;width:190px;font-weight:bold">' + i.kind.escapeHtml4() + '</td>' +
                    '<td style="padding:6px 8px;vertical-align:top"><a href="' + base + '/' + i.recordId + '" style="color:#0B5CAB;text-decoration:none">' +
                    i.title.escapeHtml4() + '</a><div style="color:#5C5C5C;font-size:12px">' +
                    (i.account == null || i.account == i.title ? '' : i.account.escapeHtml4() + ' · ') +
                    (i.detail == null ? '' : i.detail.escapeHtml4()) + '</div></td>' +
                    '<td style="padding:6px 0;vertical-align:top;text-align:right;white-space:nowrap;color:#5C5C5C">' + dueText + '</td></tr>';
            }
            h += '</table>';
        }
        h += '<div style="margin-top:20px;padding:12px 14px;background:#F3F3F3;border-radius:4px;font-size:13px">On your radar: ' +
            d.radar.get(RADAR_PROJECTS) + ' projects starting in the next 30 days · ' + d.radar.get(RADAR_RENEWALS) +
            ' contracts expiring in the next 12 months.';
        if (String.isNotBlank(dashboardId)) {
            h += ' <a href="' + base + '/analytics/dashboard/' + dashboardId + '" style="color:#0B5CAB">Open Account Lifecycle</a>';
        }
        return h + '</div></div></div>';
    }
}
