@IsTest
private class AIO_Lifecycle_Digest_Test {
    private static final String PREFIX = 'AIOTEST';

    @TestSetup
    static void makeData() {
        Account a = new Account(Name = 'Digest Test Cooperative');
        insert a;
        OpportunityStage stage = [SELECT ApiName FROM OpportunityStage WHERE IsActive = true AND IsClosed = false ORDER BY SortOrder LIMIT 1];
        Opportunity o = new Opportunity(Name = 'Digest Test Renewal', AccountId = a.Id, StageName = stage.ApiName,
            CloseDate = Date.today().addDays(3), Amount = 125000);
        o.put('Demo_External_ID__c', PREFIX + '-1');
        insert o;

        Quote q = new Quote(Name = 'Proposal – Digest Test', OpportunityId = o.Id, Status = 'Presented');
        q.put('Demo_External_ID__c', PREFIX + '-LC-Q-1');
        insert q;
        Test.setCreatedDate(q.Id, Datetime.now().addDays(-120));

        Contract c = new Contract(AccountId = a.Id, Status = 'Draft', StartDate = Date.today().addDays(-80), ContractTerm = 12);
        c.put('Demo_External_ID__c', PREFIX + '-LC-C-1');
        insert c;
        Test.setCreatedDate(c.Id, Datetime.now().addDays(-80));
        c.Status = 'Awaiting Signature';
        update c;

        WorkOrder w = new WorkOrder(AccountId = a.Id, Subject = 'Digest Test field program', Status = 'New',
            StartDate = Datetime.now().addDays(2));
        w.put('Demo_External_ID__c', PREFIX + '-LC-W-1');
        insert w;
    }

    @IsTest
    static void collectsEachAlert() {
        AIO_Lifecycle_Digest digest = new AIO_Lifecycle_Digest(PREFIX, UserInfo.getUserId(), null, null);
        Map<Id, AIO_Lifecycle_Digest.Digest> byRep = digest.collect(Date.today());
        System.assertEquals(1, byRep.size(), 'one rep owns everything');
        Set<String> kinds = new Set<String>();
        for (AIO_Lifecycle_Digest.Item i : byRep.values()[0].items) kinds.add(i.kind.replaceAll('[0-9]+', 'N'));
        System.assert(kinds.contains('Proposal out N days'), kinds);
        System.assert(kinds.contains('Contract unsigned N days'), kinds);
        System.assert(kinds.contains('Project starts'), kinds);
        System.assert(kinds.contains('Deal closes'), kinds);
        System.assert(kinds.contains('Account untouched 90+ days'), kinds);
        System.assertEquals(1, byRep.values()[0].radar.get(AIO_Lifecycle_Digest.RADAR_PROJECTS));
    }

    @IsTest
    static void sendsOneEmailPerRep() {
        AIO_Lifecycle_Digest digest = new AIO_Lifecycle_Digest(PREFIX, UserInfo.getUserId(), null, '0FK000000000000');
        Test.startTest();
        Integer sent = digest.send();
        Test.stopTest();
        System.assertEquals(1, sent);
    }

    @IsTest
    static void sendsToAnAddress() {
        AIO_Lifecycle_Digest digest = new AIO_Lifecycle_Digest(PREFIX, UserInfo.getUserId(), null, null,
            new List<String>{ 'digest.test@example.com' });
        Test.startTest();
        System.assertEquals(1, digest.send());
        Test.stopTest();
    }

    @IsTest
    static void onlyTheChosenReps() {
        User other = [SELECT Id FROM User WHERE IsActive = true AND Id != :UserInfo.getUserId() LIMIT 1];
        AIO_Lifecycle_Digest digest = new AIO_Lifecycle_Digest(PREFIX, UserInfo.getUserId(), new List<Id>{ other.Id }, null);
        System.assertEquals(0, digest.collect(Date.today()).size());
    }

    @IsTest
    static void aFailedRunRetries() {
        // a recipient that isn't a user makes setTargetObjectId fail, so send() throws
        AIO_Lifecycle_Digest digest = new AIO_Lifecycle_Digest(PREFIX, [SELECT Id FROM Account LIMIT 1].Id, null, null);
        Test.startTest();
        digest.execute(null);
        Test.stopTest();
        System.assertEquals(1, [SELECT COUNT() FROM CronTrigger WHERE CronJobDetail.Name LIKE :(digest.retryJobName() + '%')]);
    }

    @IsTest
    static void retriesStop() {
        AIO_Lifecycle_Digest digest = new AIO_Lifecycle_Digest(PREFIX, [SELECT Id FROM Account LIMIT 1].Id, null, null);
        digest.attempt = AIO_Lifecycle_Digest.MAX_RETRIES;
        Test.startTest();
        digest.execute(null);
        Test.stopTest();
        System.assertEquals(0, [SELECT COUNT() FROM CronTrigger WHERE CronJobDetail.Name LIKE 'AIO Digest AIOTEST retry%']);
    }

    @IsTest
    static void runsOnASchedule() {
        Test.startTest();
        String jobId = System.schedule('AIO digest test', '0 30 6 * * ?',
            new AIO_Lifecycle_Digest(PREFIX, UserInfo.getUserId(), null, null));
        Test.stopTest();
        System.assertNotEquals(null, jobId);
    }
}
