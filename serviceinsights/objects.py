"""
The custom objects that stand in for system-made service records, and how each reaches its standard DMO.

Agent Work, presence, case history and survey responses can't be created over the API with history
(AgentWork's timing fields are system-set; UserServicePresence, SurveyResponse, SurveyQuestionResponse and
CaseHistory aren't createable at all). Like the SDO Agentforce Observability QBrix, each gets a custom object
whose rows sync through a SalesforceDotCom data stream into a DLO that is mapped onto the same standard DMO
the real records feed, so Service Insights reads them alongside real data.

Each spec lists its fields once: (custom field, metadata type, stream dataType, DMO field). The record's Salesforce
Id becomes the DMO's ssot__Id__c: a CRM stream's primary key can only be Id, and a mapping must include the DLO's
primary key. `Key__c` is our own id, used to upsert idempotently; rows are generated linking by key, and
seed.py rewrites the survey links to record Ids after the insert (LINKS). Every object carries Demo_Id__c
(the demo slug) so reset deletes only one demo's rows.
"""

PREFIX = "AIO_Svc_"
PERMSET = "AIO_Service_Demo"
CASE_EXT_ID = "Demo_Case_ID__c"   # on Case; every service demo case is "svc-{slug}-{n}"

# (field, metadata type, stream dataType, DMO field or None)
_COMMON = [("Key__c", "ExtId", "Text", None), ("Demo_Id__c", "Text80", "Text", None)]

OBJECTS = {
    "Agent_Work": {"dmo": "ssot__AgentWork__dlm", "category": "Engagement", "event": "Request_DateTime__c",
                   "label": "AIO Svc Agent Work", "name_to": "ssot__Name__c", "fields": [
        ("User_Id__c", "Id", "Text", "ssot__UserId__c"),
        ("Queue_Id__c", "Id", "Text", "ssot__UserGroupId__c"),
        ("Related_To_Id__c", "Id", "Text", "ssot__RelatedToId__c"),
        ("Related_To_Object__c", "Text40", "Text", "ssot__RelatedToObject__c"),
        ("Status__c", "Text40", "Text", "ssot__AgentWorkStatus__c"),
        ("Request_DateTime__c", "DateTime", "DateTime", "ssot__RequestDateTime__c"),
        ("Accept_DateTime__c", "DateTime", "DateTime", "ssot__AcceptDateTime__c"),
        ("Close_DateTime__c", "DateTime", "DateTime", "ssot__CloseDateTime__c"),
        ("Handle_Time__c", "Number", "Number", "ssot__HandleTimeSeconds__c"),
        ("Active_Time__c", "Number", "Number", "ssot__ActiveTimeSeconds__c"),
        ("Speed_To_Answer__c", "Number", "Number", "ssot__SpeedToAnswerSeconds__c")]},
    "Presence": {"dmo": "ssot__AgentServicePresence__dlm", "category": "Other", "event": None,
                 "label": "AIO Svc Presence", "name_to": "ssot__Name__c", "fields": [
        ("User_Id__c", "Id", "Text", "ssot__UserId__c"),
        ("Status_Id__c", "Id", "Text", "ssot__ServicePresenceStatusId__c"),
        ("Status_Start__c", "DateTime", "DateTime", "ssot__StatusStartDate__c"),
        ("Status_End__c", "DateTime", "DateTime", "ssot__StatusEndDate__c"),
        ("Status_Duration__c", "Number", "Number", "ssot__StatusDurationSeconds__c"),
        ("Idle_Duration__c", "Number", "Number", "ssot__IdleDuration__c"),
        ("At_Capacity_Duration__c", "Number", "Number", "ssot__AtCapacityDuration__c"),
        ("Is_Away__c", "Text5", "Text", "ssot__IsAway__c")]},      # 'true'/'false': the calc compares the text
    "Case_Update": {"dmo": "ssot__CaseUpdate__dlm", "category": "Other", "event": None,
                    "label": "AIO Svc Case Update", "name_to": "ssot__Name__c", "fields": [
        ("Case_Id__c", "Id", "Text", "ssot__CaseId__c"),
        ("Status__c", "Text40", "Text", "ssot__Status__c"),
        ("Previous_Update__c", "DateTime", "DateTime", "ssot__PreviousUpdateDateTime__c")]},
    "Email": {"dmo": "ssot__EmailMessage__dlm", "category": "Engagement", "event": "Message_Date__c",
              "label": "AIO Svc Email", "name_to": "ssot__Name__c", "fields": [
        ("Case_Id__c", "Id", "Text", "ssot__CaseId__c"),
        ("Message_Date__c", "DateTime", "DateTime", "ssot__MessageDate__c"),
        ("Subject__c", "Text255", "Text", "ssot__EmailSubjectText__c"),
        ("Is_Incoming__c", "Text5", "Text", "ssot__IsIncoming__c")]},
    "Survey_Question": {"dmo": "ssot__SurveyQuestion__dlm", "category": "Other", "event": None,
                        "label": "AIO Svc Survey Question", "name_to": "ssot__Name__c", "fields": [
        ("Question_Type__c", "Text40", "Text", "ssot__SurveyQuestionType__c")]},
    "Survey_Invitation": {"dmo": "ssot__SurveyInvitation__dlm", "category": "Other", "event": None,
                          "label": "AIO Svc Survey Invitation", "name_to": "ssot__Name__c", "fields": [
        ("Sent_Date__c", "DateTime", "DateTime", "ssot__CreatedDate__c")]},
    "Survey_Subject": {"dmo": "ssot__SurveySubject__dlm", "category": "Other", "event": None,
                       "label": "AIO Svc Survey Subject", "name_to": "ssot__Name__c", "fields": [
        ("Subject_Id__c", "Id", "Text", "ssot__SurveySubjectId__c"),
        ("Subject_Object__c", "Text40", "Text", "ssot__SurveySubjectObject__c"),
        ("Parent_Id__c", "Text80", "Text", "ssot__SurveyParentId__c")]},
    "Survey_Response": {"dmo": "ssot__SurveyResponse__dlm", "category": "Other", "event": None,
                        "label": "AIO Svc Survey Response", "name_to": "ssot__Name__c", "fields": [
        ("Invitation_Id__c", "Text80", "Text", "ssot__SurveyInvitationId__c"),
        ("Completion__c", "DateTime", "DateTime", "ssot__CompletionDateTime__c")]},
    "Question_Response": {"dmo": "ssot__SurveyQuestionResponse__dlm", "category": "Other", "event": None,
                          "label": "AIO Svc Question Response", "name_to": "ssot__Name__c", "fields": [
        ("Response_Id__c", "Text80", "Text", "ssot__SurveyResponseId__c"),
        ("Question_Id__c", "Text80", "Text", "ssot__SurveyQuestionId__c"),
        ("Number_Value__c", "Number", "Number", "ssot__NumberValue__c")]},
}
# Fields that hold another service object's Key__c at insert and its record Id afterwards: {object: {field: target}}
LINKS = {"Survey_Subject": {"Parent_Id__c": "Survey_Invitation"},
         "Survey_Response": {"Invitation_Id__c": "Survey_Invitation"},
         "Question_Response": {"Response_Id__c": "Survey_Response", "Question_Id__c": "Survey_Question"}}
# Insert order: nothing references a later object (links are keys, so order only matters for readability)
ORDER = ["Survey_Question", "Agent_Work", "Presence", "Case_Update", "Email",
         "Survey_Invitation", "Survey_Subject", "Survey_Response", "Question_Response"]


def api(obj):
    return f"{PREFIX}{obj}__c"


def stream_name(obj):
    return f"{PREFIX}{obj}_c_Home"


def fields(obj):
    return _COMMON + OBJECTS[obj]["fields"]


# ── metadata ────────────────────────────────────────────────────────────────

_TYPES = {
    "ExtId": "<type>Text</type><length>80</length><externalId>true</externalId><unique>true</unique><caseSensitive>true</caseSensitive>",
    "Text80": "<type>Text</type><length>80</length>",
    "Text40": "<type>Text</type><length>40</length>",
    "Text5": "<type>Text</type><length>5</length>",
    "Text255": "<type>Text</type><length>255</length>",
    "Id": "<type>Text</type><length>18</length>",
    "Number": "<type>Number</type><precision>14</precision><scale>0</scale>",
    "DateTime": "<type>DateTime</type>",
}
_XML = '<?xml version="1.0" encoding="UTF-8"?>\n'
_NS = 'xmlns="http://soap.sforce.com/2006/04/metadata"'


def _label(f):
    return f[:-3].replace("_", " ")


def metadata_files():
    """{relative path: xml} for the custom objects, the Case external id field and the permission set."""
    out = {}
    for obj, spec in OBJECTS.items():
        base = f"objects/{api(obj)}"
        out[f"{base}/{api(obj)}.object-meta.xml"] = (
            f"{_XML}<CustomObject {_NS}><label>{spec['label']}</label><pluralLabel>{spec['label']}</pluralLabel>"
            f"<nameField><label>Name</label><type>Text</type></nameField><deploymentStatus>Deployed</deploymentStatus>"
            f"<sharingModel>ReadWrite</sharingModel><description>Synthetic service history for AIO Service Insights demos "
            f"(maps to {spec['dmo']}).</description></CustomObject>\n")
        for f, t, _, _ in fields(obj):
            out[f"{base}/fields/{f}.field-meta.xml"] = (
                f"{_XML}<CustomField {_NS}><fullName>{f}</fullName><label>{_label(f)}</label>{_TYPES[t]}</CustomField>\n")
    out[f"objects/Case/fields/{CASE_EXT_ID}.field-meta.xml"] = (
        f"{_XML}<CustomField {_NS}><fullName>{CASE_EXT_ID}</fullName><label>Demo Case ID</label>{_TYPES['ExtId']}"
        f"<description>Set on cases AIO Service Insights demos create (svc-...). Rev Intel cases leave it blank.</description>"
        f"</CustomField>\n")
    objs, flds = [], []   # the metadata API wants each element type grouped, in schema order
    for obj in OBJECTS:
        objs.append(f"<objectPermissions><allowCreate>true</allowCreate><allowDelete>true</allowDelete><allowEdit>true</allowEdit>"
                    f"<allowRead>true</allowRead><modifyAllRecords>true</modifyAllRecords><object>{api(obj)}</object>"
                    f"<viewAllRecords>true</viewAllRecords></objectPermissions>")
        for f, _, _, _ in fields(obj):
            flds.append(f"<fieldPermissions><editable>true</editable><field>{api(obj)}.{f}</field><readable>true</readable></fieldPermissions>")
    flds.append(f"<fieldPermissions><editable>true</editable><field>Case.{CASE_EXT_ID}</field><readable>true</readable></fieldPermissions>")
    out[f"permissionsets/{PERMSET}.permissionset-meta.xml"] = (
        f"{_XML}<PermissionSet {_NS}>{''.join(flds)}<label>AIO Service Demo</label>{''.join(objs)}</PermissionSet>\n")
    return out


def destructive_members():
    return {"CustomObject": [api(o) for o in OBJECTS], "PermissionSet": [PERMSET],
            "CustomField": [f"Case.{CASE_EXT_ID}"]}


# ── Data Cloud ──────────────────────────────────────────────────────────────

def _dlo_field(f):
    """CRM stream field names swap __c for _c (Key__c -> Key_c); the DLO field is that plus __c."""
    return f[:-3] + "_c" if f.endswith("__c") else f


def stream_payload(obj):
    spec = OBJECTS[obj]
    reps = [{"name": "Id", "label": "Id", "dataType": "Text", "isPrimaryKey": True},
            {"name": "Name", "label": "Name", "dataType": "Text", "isPrimaryKey": False}]
    reps += [{"name": _dlo_field(f), "label": _label(f), "dataType": dt, "isPrimaryKey": False} for f, _, dt, _ in fields(obj)]
    reps += [{"name": n, "label": n, "dataType": dt, "isPrimaryKey": False}
             for n, dt in (("CreatedDate", "DateTime"), ("SystemModstamp", "DateTime"), ("IsDeleted", "Text"))]
    info = {"label": stream_name(obj), "category": spec["category"], "dataspaceInfo": [{"name": "default"}],
            "recordModifiedFieldName": "SystemModstamp", "dataLakeFieldInputRepresentations": reps}
    if spec["event"]:
        info["eventDateTimeFieldName"] = _dlo_field(spec["event"])
    return {"name": stream_name(obj), "label": stream_name(obj), "datastreamType": "SFDC",
            "connectorInfo": {"connectorType": "SalesforceDotCom",
                              "connectorDetails": {"name": "SalesforceDotCom_Home", "sourceObject": api(obj)}},
            "dataLakeObjectInfo": info}


def mapping_payload(obj, dlo):
    spec = OBJECTS[obj]
    fm = [{"sourceFieldDeveloperName": "Id__c", "targetFieldDeveloperName": "ssot__Id__c"},
          {"sourceFieldDeveloperName": "Name__c", "targetFieldDeveloperName": spec["name_to"]}]
    fm += [{"sourceFieldDeveloperName": _dlo_field(f) + "__c", "targetFieldDeveloperName": to}
           for f, _, _, to in fields(obj) if to]
    return {"sourceEntityDeveloperName": dlo, "targetEntityDeveloperName": spec["dmo"], "fieldMapping": fm}
