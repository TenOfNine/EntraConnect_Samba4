"""The settings of azure.conf as the configuration assistant shows them, and how its
answers are written back. Defaults are those of run_sync.py when a key is missing."""
from dataclasses import dataclass, field


@dataclass
class Field:
    key: str
    label: str
    kind: str = "text"          # text, password, bool, int, choice, dnlist
    help: str = ""
    default: object = None      # value run_sync.py uses when the key is missing
    required: bool = False      # run_sync.py fails without it
    keep_empty: bool = False    # written even when empty (run_sync.py reads it unconditionally)
    choices: tuple = ()
    minimum: int = 0
    maximum: int = None


@dataclass
class Step:
    title: str
    description: str
    fields: list = field(default_factory=list)


STEPS = [
    Step("Connect to Microsoft Entra",
         "The tenant to synchronize to and how to reach it.", [
             Field("azureadname", "Tenant domain", required=True,
                   help="A verified domain of the tenant, for example contoso.com."),
             Field("tenant_id", "Tenant ID", help="Leave empty to look it up from the tenant domain."),
             Field("entra_aba_dir", "Certificate directory", default="/root/entra_aba",
                   help="Directory with the PFX application identity."),
             Field("proxy", "Proxy", keep_empty=True, help="For example http://proxy:3128. Empty: no proxy."),
             Field("verify", "TLS verification", default="True",
                   help="True, False, or the path of a CA certificate (for firewalls with TLS inspection)."),
             Field("entra_certificate_days", "Certificate validity (days)", kind="int", default=90, minimum=7,
                   maximum=365, help="For new certificates (setup, renewal, recovery). Each run renews the "
                   "certificate when a third of this is left, at most 30 days before it expires."),
             Field("token_retry_max", "Token retries", kind="int",
                   help="How often to ask for an access token while permissions propagate. Empty: 10 times in "
                   "scheduled runs, without limit in a terminal."),
             Field("token_retry_sleep", "Seconds between retries", kind="int", default=60),
             Field("token_retry_sleep_increment_by", "Wait increment (seconds)", kind="int", default=0),
             Field("token_retry_sleep_multiplier", "Wait multiplier", kind="int", default=1, minimum=1),
         ]),
    Step("Connect to Samba",
         "Where the directory is read from. The defaults fit a domain controller with Samba from Debian.", [
             Field("url", "Samba database or LDAP URL", default="/var/lib/samba/private/sam.ldb",
                   help="On a member server: ldap://dc.example.lan:389 together with an account below."),
             Field("pathsmbconf", "smb.conf", default="/etc/samba/smb.conf"),
             Field("user_ad", "Account", help="Only for LDAP: an account allowed to replicate passwords."),
             Field("password_ad", "Password", kind="password"),
         ]),
    Step("Domain and OU filtering",
         "Which parts of the directory are synchronized. Empty: the whole domain.", [
             Field("basedn", "Base DN for all objects", kind="dnlist"),
             Field("basedn_user", "Base DN for users", kind="dnlist", help="Overrides the base DN for users."),
             Field("basedn_group", "Base DN for groups", kind="dnlist"),
             Field("basedn_computer", "Base DN for computers", kind="dnlist"),
             Field("custom_filter_user", "Extra LDAP filter for users",
                   help="Added to the search, for example to synchronize only members of a group (see README)."),
             Field("custom_filter_group", "Extra LDAP filter for groups"),
             Field("custom_filter_computer", "Extra LDAP filter for computers"),
         ]),
    Step("Uniquely identifying your users",
         "How objects are matched with Microsoft Entra. Change these only before the first synchronization.", [
             Field("SourceAnchorAttr", "Source anchor", kind="choice", required=True,
                   choices=("objectGUID", "objectSid", "objectSID_str"),
                   help="objectSID_str is only for installations of the first version of this project."),
             Field("use_msDSConsistencyGuid_if_exist", "Use ms-DS-ConsistencyGuid when set", kind="bool", required=True),
             Field("write_msDSConsistencyGuid_if_empty", "Write ms-DS-ConsistencyGuid when empty", kind="bool",
                   required=True),
             Field("alternate_login_id_attr", "Sign-in attribute", kind="choice", default="userPrincipalName",
                   choices=("userPrincipalName", "mail"),
                   help="mail is not recommended: it breaks single sign-on."),
         ]),
    Step("Optional features",
         "What is synchronized in addition to users and groups, and how deletions are handled.", [
             Field("hash_synchronization", "Password hash synchronization", kind="bool", required=True),
             Field("sync_device", "Device synchronization (hybrid join)", kind="bool", required=True),
             Field("create_service_connection_point", "Create service connection point", kind="bool",
                   required=True, help="Lets Windows clients find the tenant for hybrid join."),
             Field("enable_single_sign_on", "Seamless single sign-on", kind="bool", default=False,
                   help="Creating and renewing the AZUREADSSOACC account needs an interactive run."),
             Field("do_delete", "Delete objects in Entra that are gone on-premises", kind="bool", required=True),
             Field("max_deletions", "Deletion limit per run", kind="int", default=10,
                   help="A run that would delete more users, groups and devices than this changes nothing and "
                        "fails. 0 allows no deletion at all."),
             Field("calculate_deletions_based_on_last_sync", "Calculate deletions from the last sync",
                   kind="bool", default=False,
                   help="Faster: compares with the state database instead of asking Microsoft Entra."),
             Field("warning_duplicate_mail_value", "Warn about duplicate mail addresses", kind="bool", default=True),
         ]),
    Step("Staging mode and files",
         "In staging mode runs only log what they would change.", [
             Field("dry_run", "Staging mode", kind="bool", required=True),
             Field("dbpath", "State database", required=True),
             Field("logfile", "Log file", default="/var/log/azure_ad_sync"),
             Field("lockfile", "Lock file", help="Empty: the state database path with .lock appended."),
             Field("folder_callback_python", "Callback directory",
                   help="Directory with callbackaadsync.py. Empty: no callbacks."),
             Field("synchronization_interval_service", "Interval in service mode (seconds)", kind="int", default=60),
         ]),
]

FIELDS = {f.key: f for step in STEPS for f in step.fields}


def current_value(doc, f):
    """The value run_sync.py would use: bool for bool fields, else text ('' when unset)."""
    if f.kind == "bool":
        try:
            return doc.getboolean(f.key, bool(f.default))
        except ValueError:
            return bool(f.default)
    value = doc.get(f.key)
    return value if value is not None else ""


def validate(f, value):
    """Error text, or '' if the value can be saved."""
    if f.kind == "bool":
        return ""
    value = value.strip()
    if f.required and not value:
        return f"{f.label} is required."
    if f.kind == "int" and value:
        try:
            number = int(value)
        except ValueError:
            return f"{f.label} must be a whole number."
        if number < f.minimum:
            return f"{f.label} must be at least {f.minimum}."
        if f.maximum is not None and number > f.maximum:
            return f"{f.label} must be at most {f.maximum}."
    return ""


def apply(doc, f, value):
    """Write one answer into doc, changing nothing when it equals what is already in effect."""
    if f.kind == "bool":
        present = doc.has(f.key)
        try:
            valid = doc.getboolean(f.key, None) is not None
        except ValueError:
            valid = False
        if value != current_value(doc, f) or (f.required and not present) or (present and not valid):
            doc.set(f.key, bool(value))
        return
    value = value.strip()
    if not doc.has(f.key) and f.default is not None and value == str(f.default):
        return      # the default is already in effect
    if not value and not f.keep_empty:
        if doc.has(f.key):
            doc.unset(f.key)
        return
    if doc.get(f.key) != value or not doc.readable(f.key):
        doc.set(f.key, value)


FILTER_KEYS = {"basedn", "basedn_user", "basedn_group", "basedn_computer",
               "custom_filter_user", "custom_filter_group", "custom_filter_computer"}


def warnings(old, new):
    """Consequences of the changes from old to new that the user must see before saving."""
    def b(doc, key):
        return current_value(doc, FIELDS[key])

    changed = {k.lower() for k, _, _ in old.diff(new)}
    result = []
    if {"sourceanchorattr", "use_msdsconsistencyguid_if_exist"} & changed:
        result.append("The source anchor changes. Microsoft Entra will delete the synchronized objects and "
                      "create them again. Licenses, cloud group memberships and other cloud data do not carry over.")
    if b(new, "do_delete") and not b(new, "dry_run") and {f.lower() for f in FILTER_KEYS} & changed:
        result.append("The filtering changes while deletion is enabled. Objects that are no longer inside the "
                      "filter will be deleted in Microsoft Entra at the next run. Consider a preview run first.")
    if b(old, "dry_run") and not b(new, "dry_run"):
        result.append("Staging mode is turned off. The next run changes Microsoft Entra.")
    def limit(doc):
        try:
            return int(doc.get("max_deletions") or FIELDS["max_deletions"].default)
        except ValueError:
            return FIELDS["max_deletions"].default

    if b(new, "do_delete") and limit(new) > limit(old):
        result.append(f"The deletion limit rises from {limit(old)} to {limit(new)} objects per run. Check a preview "
                      "run first, and lower the limit again after an exceptional clean-up.")
    if not b(old, "do_delete") and b(new, "do_delete"):
        result.append("Deletion is turned on. Objects missing on-premises will be deleted in Microsoft Entra.")
    if not b(old, "sync_device") and b(new, "sync_device") and b(new, "do_delete"):
        result.append("Device synchronization is turned on together with deletion. Check the device deletions "
                      "of a preview run before the first real run.")
    return result
