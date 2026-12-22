#!/usr/bin/env python3
import os
import sys
import json
import ldb
import base64
import datetime
import logging
import random
import string

from samba.auth import system_session
from samba.credentials import Credentials
from samba.samdb import SamDB
from samba import param
from AADInternals_python.AADInternals import AADInternals, SYNC_SCOPE

from samba.dsdb import UF_ACCOUNTDISABLE
from AdAccountReader import AdAccountReader

import optparse
import samba.getopt as options

logging.getLogger("adal-python").setLevel(logging.WARN)

logger = logging.getLogger("azure_ad_sync")
logger.setLevel(logging.INFO)

# Set by run_sync.py for the duration of one run: run_id and dry_run are added
# to every log entry, so entries can be grouped by run and preview runs told apart.
log_context = {}
# Number of log entries per type in the current run, reported in run_end.
log_counters = {}

def write_log_json_data(action,data):
    record = {'type':action,'timestamp': str(datetime.datetime.utcnow())}
    record.update(log_context)
    record['data'] = data
    log_counters[action] = log_counters.get(action, 0) + 1
    logger.info(json.dumps(record))

class DeletionLimitExceeded(Exception):
    """A run would delete more objects in Entra than max_deletions allows."""

DEFAULT_MAX_DELETIONS = 10

# (connect, read) seconds for requests that set no timeout of their own.
DEFAULT_HTTP_TIMEOUT = (30, 300)

def set_default_http_timeout():
    """Give every request without a timeout DEFAULT_HTTP_TIMEOUT.

    The submodule sends some requests without one; if Microsoft or a firewall never
    answers, the run would wait forever, hold the lock and stop all later runs.
    """
    from requests.adapters import HTTPAdapter
    if getattr(HTTPAdapter.send, '_default_timeout', False):
        return
    original = HTTPAdapter.send
    def send(self, request, stream=False, timeout=None, *args, **kwargs):
        return original(self, request, stream, DEFAULT_HTTP_TIMEOUT if timeout is None else timeout, *args, **kwargs)
    send._default_timeout = True
    HTTPAdapter.send = send

def acquire_run_lock(path, wait=5):
    """Return the open lock file, or None if another run holds it for `wait` seconds.

    The interface probes the lock for an instant to show whether a run is active; the
    short wait keeps such a probe from making a run skip.
    """
    import fcntl
    import time
    lock = open(path, 'a')
    deadline = time.monotonic() + wait
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return lock
        except BlockingIOError:
            if time.monotonic() >= deadline:
                lock.close()
                return None
            time.sleep(0.1)

def generate_password(length=127):
    special_chars = "!#$%()*+,-./:;=?@[\\]^_{|}~"
    password = [random.choice(string.ascii_lowercase), random.choice(string.ascii_uppercase), random.choice(string.digits), random.choice(special_chars)]
    password += random.choices(string.ascii_letters + string.digits + special_chars, k=length - 4)
    random.shuffle(password)
    return ''.join(password)

DEFAULT_CERTIFICATE_DAYS = 90

def renewal_threshold(days):
    """Days before expiry at which a run renews the certificate: a third of its validity,
    at most 30 (the submodule's own default for 90 days)."""
    return max(1, min(30, int(days) // 3))

def configure_certificate_lifetime(days, read_only=False):
    """Make the submodule create and renew certificates valid for `days` days, or, with
    read_only, only use the existing certificate.

    AADInternals.__init__ calls ensure_identity() with its defaults (90 days, renewal 30
    days before expiry); the submodule offers no setting, so its reference is wrapped.
    """
    import functools
    from AADInternals_python import AADInternals as module
    if not 7 <= int(days) <= 365:
        raise ValueError('entra_certificate_days must be between 7 and 365, not %s' % days)
    original = getattr(module, '_unwrapped_ensure_identity', module.ensure_identity)
    module._unwrapped_ensure_identity = original
    if read_only:
        module.ensure_identity = existing_identity
    else:
        module.ensure_identity = functools.partial(original, days=int(days), threshold=renewal_threshold(days))

def existing_identity(base, tenant_id, **_):
    """Read-only stand-in for the submodule's ensure_identity(), used by dry runs:
    never creates the application, renews the certificate or removes old keys."""
    from AADInternals_python import _aad_certificate_manager as acm
    state = acm.read_state(base)
    if not state or state.get('status') != 'ready':
        raise RuntimeError('The Entra application identity in %s is not set up yet; a dry run does not create it' % base)
    if state.get('tenant_id') != tenant_id:
        raise RuntimeError('The certificate directory belongs to another tenant; no action was taken')
    pwd = acm.password(base)
    pfx = acm.active_pfx(base)
    _, certificate = acm.load_pfx(pfx, pwd)
    if certificate.not_valid_after_utc <= acm.now():
        raise RuntimeError('PFX certificate expired: administrator intervention is required')
    return {'app_id': state['app_id'], 'pfx_path': pfx, 'passphrase': pwd.decode('utf-8')}

def certificate_status(entra_aba_dir):
    """State of the Entra application identity in entra_aba_dir, without network access.

    {'configured': False} before the first setup; otherwise tenant_id, app_id, status,
    pending_rotation, retired_keys and, when ready, expires and days_remaining.
    """
    from pathlib import Path
    from AADInternals_python import _aad_certificate_manager as acm

    base = Path(entra_aba_dir).expanduser().resolve()
    state = acm.read_state(base)
    if not state:
        return {'configured': False}
    result = {'configured': True,
              'tenant_id': state.get('tenant_id'),
              'app_id': state.get('app_id'),
              'status': state.get('status'),
              'pending_rotation': bool(state.get('pending_cert')),
              'retired_keys': len(state.get('retired', []))}
    if state.get('status') == 'ready':
        _, certificate = acm.load_pfx(acm.active_pfx(base), acm.password(base))
        result['expires'] = acm.iso(certificate.not_valid_after_utc)
        result['days_remaining'] = round((certificate.not_valid_after_utc - acm.now()).total_seconds() / 86400, 1)
    return result

class AdConnect():

    def __init__(self, entra_aba_dir="/root/entra_aba"):


        self.proxiesconf = None

        self.domain= None
        self.tenant_id= None
        self.entra_aba_dir = entra_aba_dir

        self.dry_run=True
        self.sync_device=False
        use_get_syncobjects = True

        self.az = None
        self.dict_az_user={}
        self.dict_az_group={}
        self.dict_az_devices={}
        self.verify=True
        # Optional retry policy for Entra permission propagation, see
        # acquire_application_token(). None waits forever.
        self.retry=None
        # Validity of new Entra certificates in days (azure.conf: entra_certificate_days).
        self.certificate_days=DEFAULT_CERTIFICATE_DAYS

    def connect(self):
        if not self.az:
            set_default_http_timeout()
            configure_certificate_lifetime(self.certificate_days, read_only=self.dry_run)
            self.az = AADInternals(proxies=self.proxiesconf,
                                   tenant_id=self.tenant_id,
                                   entra_aba_dir=self.entra_aba_dir,
                                   domain=self.domain,
                                   verify=self.verify,
                                   retry=self.retry)
            self.az.get_token(scopes=[SYNC_SCOPE])
            self.tenant_id = self.az.tenant_id


    def enable_ad_sync(self):
        self.connect()
        if not self.dry_run:
            self.az.set_adsyncenabled(enabledirsync=True)

    def ad_sync_enabled(self):
        """Whether the tenant accepts directory synchronization, asked with the
        application's own token: turning it on needs an administrator sign-in."""
        self.connect()
        try:
            self.az.get_syncobjects(False)
        except Exception as e:
            if 'Identity synchronization is not yet activated for this company' in str(e):
                return False
            raise
        return True

    def set_desktop_sso_enabled(self):
        self.connect()
        if not self.dry_run:
            self.az.set_desktop_sso_enabled(enable=True)

    def set_desktop_sso(self, domain_name: str, password: str, computer_name: str = "AZUREADSSOACC", enable: bool = True):
        self.connect()
        if not self.dry_run:
            self.az.set_desktop_sso( domain_name, password, computer_name, enable)

    def enable_password_hash_sync(self):
        self.connect()
        if not self.dry_run:
            self.az.set_sync_features(enable_features=['PasswordHashSync'])

    def send_obj_to_az(self,entry):
        self.connect()
        if not self.dry_run:
            self.az.set_azureadobject(**entry)

    def delete_user(self,entry):
        self.connect()
        if not self.dry_run:
            self.az.remove_azureadoject(sourceanchor=entry,objecttype='User')

    def delete_group(self,entry):
        self.connect()
        if not self.dry_run:
            self.az.remove_azureadoject(sourceanchor=entry,objecttype='Group')

    def delete_device(self,entry):
        self.connect()
        if not self.dry_run:
            self.az.remove_azureadoject(sourceanchor=entry,objecttype='Device')            

    def generate_all_dict(self):
        self.connect()
        self.dict_az_user = {}
        self.dict_az_group = {}
        self.dict_az_devices = {}

        for user in self.az.list_users(select="onPremisesImmutableId,userPrincipalName,onPremisesSyncEnabled"):
            if not user.get('onPremisesImmutableId'):
                continue
            if not user.get('onPremisesSyncEnabled'):
                continue
            self.dict_az_user[user["onPremisesImmutableId"]] = user

        if not self.use_get_syncobjects:
            return

        try:
            list_groups = self.az.list_groups(include_immutable_id=True, select="id")
        except Exception as e:
            if 'Identity synchronization is not yet activated for this company' in str(e):
                list_groups = []
            else:
                raise

        for group in list_groups:
            if not group.get('onPremisesImmutableId'):
                continue
            self.dict_az_group[group["onPremisesImmutableId"]] = group

        if self.sync_device:
            self.dict_az_devices = self.get_dict_az_devices()

    def get_dict_az_devices(self):
        """Return the devices Entra holds as synchronized from on-premises, by SourceAnchor.

        They come from the Entra synchronization objects (ReadBackAzureADSyncObjects),
        whose CloudAnchor starts with "Device_". Unlike the Graph "devices" endpoint,
        this needs no Graph permission beyond what the application already has.
        """
        self.connect()
        result = {}
        try:
            sync_objects = self.az.get_syncobjects(False)
        except Exception as e:
            if 'Identity synchronization is not yet activated for this company' in str(e):
                sync_objects = []
            else:
                raise

        if isinstance(sync_objects, dict):
            sync_objects = [sync_objects]

        for entry in sync_objects:
            if not isinstance(entry, dict):
                continue
            properties = (entry.get('b:PropertyValues') or {}).get('c:KeyValueOfstringanyType') or []
            if isinstance(properties, dict):
                properties = [properties]
            values = {}
            for prop in properties:
                value = prop.get('c:Value')
                if isinstance(value, dict):
                    value = value.get('#text')
                values[prop.get('c:Key')] = value

            cloudanchor = values.get('CloudAnchor') or ''
            sourceanchor = values.get('SourceAnchor')
            if not cloudanchor.startswith('Device_') or not sourceanchor:
                continue
            result[sourceanchor] = {'SourceAnchor': sourceanchor,
                                    'CloudAnchor': cloudanchor,
                                    'displayName': values.get('DisplayName'),
                                    'usertype': 'Device'}

        write_log_json_data('entra_synchronized_devices', {'source': 'ReadBackAzureADSyncObjects',
                                                           'count': len(result)})
        return result

    def send_hashnt(self,hashnt,sourceanchor):
        self.connect()
        if not self.dry_run:
            self.az.set_userpassword(hashnt=hashnt,sourceanchor=sourceanchor)


class SambaInfo():

    def __init__(self, smbconf="/etc/samba/smb.conf",url='/var/lib/samba/private/sam.ldb',SourceAnchorAttr="objectSid",basedn=None,alternate_login_id_attr=None,basedn_user=None,basedn_group=None,basedn_computer=None,custom_filter_user='',custom_filter_group='',custom_filter_computer='',user=None,password=None):

        self.callback_calculated_user   = None
        self.callback_calculated_hashnt = None
        self.callback_calculated_group  = None
        self.callback_calculated_device = None
        self.warning_duplicate_mail_value = True

        # SAMDB
        lp = param.LoadParm()
        lp.load(smbconf)
        self.domaine = lp.get('realm').lower()

        self.alternate_login_id_attr = alternate_login_id_attr

        creds = Credentials()
        creds.guess(lp)
        
        self.user = None
        if user or password:
            creds.set_username(user)
            self.user = user
            creds.set_password(password)

        self.samdb_loc = SamDB(url=url,session_info=system_session(),credentials=creds, lp=lp)
        if user : 
            self.account_reader = AdAccountReader(url.split('//')[1].split(':')[0], lp, creds,samdb=self.samdb_loc)

        self.default_basedn = self.samdb_loc.get_default_basedn()
        self.basedn = [str(self.default_basedn)]

        if basedn:
            if type(basedn) == list :
                self.basedn = basedn 
            else:
                self.basedn = [bdn.strip() for bdn in basedn.split('|')]

        self.basedn_user = self.basedn
        if basedn_user:
            if type(basedn_user) == list :
                self.basedn_user = basedn_user
            else:
                self.basedn_user = [bdn.strip() for bdn in basedn_user.split('|')]

        self.basedn_group = self.basedn
        if basedn_group:
            if type(basedn_group) == list :
                self.basedn_group = basedn_group
            else:
                self.basedn_group = [bdn.strip() for bdn in basedn_group.split('|')]

        self.basedn_computer = self.basedn
        if basedn_computer:
            if type(basedn_computer) == list :
                self.basedn_computer = basedn_computer
            else:
                self.basedn_computer = [bdn.strip() for bdn in basedn_computer.split('|')]

        self.custom_filter_computer = ''
        if custom_filter_computer:
            self.custom_filter_computer = custom_filter_computer

        self.custom_filter_user = ''
        if custom_filter_user:
            self.custom_filter_user = custom_filter_user

        self.custom_filter_group = ''
        if custom_filter_group:
            self.custom_filter_group = custom_filter_group


        self.dict_all_users_samba={}
        self.dict_all_device_samba={}
        self.all_dn={}
        self.dict_id_hash = {}
        self.SourceAnchorAttr = SourceAnchorAttr

        self.dry_run=True
        self.write_msDSConsistencyGuid_if_empty = None
        self.use_msDSConsistencyGuid_if_exist = None
        self.add_device= False

    def check_service_connection_point_existe(self):
        configurationdn =  str(self.samdb_loc.get_config_basedn())
        return  bool(self.samdb_loc.search(base=configurationdn,expression='(&(cn=62a0ff2e-97b9-4513-943f-0d221bd30080)(objectClass=serviceConnectionPoint))'))

    def azure_ad_sso_user_expire(self):
        for u in self.samdb_loc.search(base=self.samdb_loc.get_default_basedn(),expression='(servicePrincipalName=HOST/autologon.microsoftazuread-sso.com)'):
            pwd_last_set_timestamp = int(u['pwdLastSet'][0])
            if pwd_last_set_timestamp == 0:
                return True
            pwd_last_set_date = datetime.datetime(1601, 1, 1) + datetime.timedelta(seconds=pwd_last_set_timestamp // 10**7)
            return pwd_last_set_date < datetime.datetime.utcnow() - datetime.timedelta(days=30)

    def azure_ad_sso_user_exist(self):
        return bool(self.samdb_loc.search(base=self.samdb_loc.get_default_basedn(),expression='(servicePrincipalName=HOST/autologon.microsoftazuread-sso.com)'))

    def create_azureadssoacc(self,computername='azureadssoacc'):
        if self.dry_run:
            return
        self.samdb_loc.newcomputer(computername,service_principal_name_list=["HOST/aadg.windows.net.nsatc.net","HOST/autologon.microsoftazuread-sso.com"])

    def set_password_azureadssoacc(self,password=None,computername='azureadssoacc'):
        if self.dry_run:
            return
        self.samdb_loc.setpassword(search_filter='(samAccountName=%s$)' % computername,password=password,force_change_at_next_login=False)

    def write_service_connection_point(self,tenant_id,azureadname):

        configurationdn =  str(self.samdb_loc.get_config_basedn())

        ldif_data = """dn: CN=Device Registration Configuration,CN=Services,%s
changetype: add
objectClass: container""" % configurationdn
        self.samdb_loc.modify_ldif(ldif_data)

        ldif_data = """dn: CN=62a0ff2e-97b9-4513-943f-0d221bd30080,CN=Device Registration Configuration,CN=Services,%s
changetype: add
objectClass: serviceConnectionPoint
keywords: azureADName:%s
keywords: azureADId:%s""" % (configurationdn,azureadname,tenant_id)

        self.samdb_loc.modify_ldif(ldif_data)

    def return_source_anchor(self,entry):

        sid = self.samdb_loc.schema_format_value("objectSID", entry["objectSID"][0]).decode('utf-8')

        if sid.startswith('S-1-5-32-'):
            return ""
        if int(sid.rsplit('-',)[-1]) < 1000:
            return ""

        if self.SourceAnchorAttr.lower() == "objectSID_str".lower():
            SourceAnchor = sid
        else:
            SourceAnchor = entry[self.SourceAnchorAttr][0]

        if type(SourceAnchor) == str:
            SourceAnchor = SourceAnchor.encode('utf-8')

        msDSConsistencyGuid = entry.get("ms-DS-ConsistencyGuid",[b''])[0]

        if self.use_msDSConsistencyGuid_if_exist:
            if msDSConsistencyGuid :
                SourceAnchor = msDSConsistencyGuid

        try:
            decode_SourceAnchor = SourceAnchor.decode('utf-8')
        except:
            decode_SourceAnchor= base64.b64encode(SourceAnchor).decode('utf-8')

        if self.write_msDSConsistencyGuid_if_empty:
            if not msDSConsistencyGuid :
                ldif_data = """dn: %s
changetype: modify
replace: ms-DS-ConsistencyGuid
ms-DS-ConsistencyGuid:: %s
""" % (entry['distinguishedName'][0].decode('utf-8'), base64.b64encode(SourceAnchor).decode('utf-8'))
                write_log_json_data('set_ms-DS-ConsistencyGuid',{'ms-DS-ConsistencyGuid':decode_SourceAnchor,'dn':entry['distinguishedName'][0].decode('utf-8')})
                if not self.dry_run:
                    self.samdb_loc.modify_ldif(ldif_data)

        return decode_SourceAnchor



    def generate_all_dict(self):
        self.dict_all_users_samba={}
        self.all_dn={}
        self.dict_id_hash = {}
        # Search all users

        result_user = []
        for bdn_user in self.basedn_user:
                result_user.extend(self.samdb_loc.search(base=bdn_user, expression=r"(&(objectClass=user)(!(objectClass=computer))%s)" % self.custom_filter_user))

        dict_mail_dn={}
        for user in result_user:

            # Update if password different in dict mail pwdlastset
            if self.user :
                account_attributes = self.account_reader.get_account_attributes(user['distinguishedName'][0].decode('utf-8'), decrypted=True)
                hashnt = self.account_reader.get_unicodePwd(account_attributes)
                if not hashnt :
                    hashnt = 'XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX'
                else:
                    hashnt = hashnt.hex().upper()
            else:
                passwordattr = 'unicodePwd'
                password = self.samdb_loc.search(self.samdb_loc.get_default_basedn(),expression="(sAMAccountName=%s)" % str(user["sAMAccountName"]) ,scope=ldb.SCOPE_SUBTREE,attrs=[passwordattr])[0]
                if not passwordattr in password:
                    continue
                hashnt = password[passwordattr][0].hex().upper()

            SourceAnchor = self.return_source_anchor(user)
            dn = user['distinguishedName'][0].decode('utf-8')

            if int(user["userAccountControl"][0]) & UF_ACCOUNTDISABLE:
                enabled = False
            else:
                enabled = True

            if enabled :
                accountexpire = int(user['accountExpires'][0].decode('utf-8'))
                if not accountexpire in (0,9223372036854775807):
                    epoch_start = datetime.datetime(1601, 1, 1)
                    expiration_date = epoch_start + datetime.timedelta(microseconds=accountexpire // 10)
                    if expiration_date < datetime.datetime.utcnow():
                        enabled = False

            data = {
                       "SourceAnchor"               : SourceAnchor,
                       "accountEnabled"             : enabled,
                       "userPrincipalName"          : user.get(self.alternate_login_id_attr,[b''])[0].decode('utf-8'),
                       "onPremisesSamAccountName"   : user.get("sAMAccountName",[b''])[0].decode('utf-8'),
                       "onPremisesDistinguishedName": str(user["dn"]),
                       "dnsDomainName"              : self.domaine,
                       "manager"                    : self.return_source_anchor(self.samdb_loc.search(self.samdb_loc.get_default_basedn(),expression="(distinguishedName=%s)" % user.get("manager")[0].decode('utf-8'),attrs=[self.SourceAnchorAttr,'objectSID','distinguishedName','ms-DS-ConsistencyGuid'])[0]) if user.get("manager") else ''  ,
                       "displayName"                : user.get("displayName",[b''])[0].decode('utf-8'),
                       "onPremiseSecurityIdentifier": base64.b64encode(user["objectSid"][0]).decode('utf-8'),
                       "userCertificate"            : [base64.b64encode(c).decode('utf-8') for c in user.get("userCertificate",[])],
                       "givenName"                  : user.get("givenName",[b''])[0].decode('utf-8'),
                       "surname"                    : user.get("sn",[b''])[0].decode('utf-8'),
                       "commonName"                 : user.get("cn",[b''])[0].decode('utf-8'),
                       "physicalDeliveryOfficeName" : user.get("physicalDeliveryOfficeName",[b''])[0].decode('utf-8'),
                       "department"                 : user.get("department",[b''])[0].decode('utf-8'),
                       "employeeId"                 : user.get("employeeId",[b''])[0].decode('utf-8'),
                       "streetAddress"              : user.get("streetAddress",[b''])[0].decode('utf-8'),
                       "city"                       : user.get("city",[b''])[0].decode('utf-8'),
                       "state"                      : user.get("state",[b''])[0].decode('utf-8'),
                       "telephoneNumber"            : user.get("telephoneNumber",[b''])[0].decode('utf-8'),
                       "company"                    : user.get("company",[b''])[0].decode('utf-8'),
                       "employeeType"               : user.get("employeeType",[b''])[0].decode('utf-8'),
                       "facsimileTelephoneNumber"   : user.get("facsimileTelephoneNumber",[b''])[0].decode('utf-8'),
                       "mail"                       : user.get("mail",[b''])[0].decode('utf-8'),
                       "mobile"                     : user.get("mobile",[b''])[0].decode('utf-8'),
                       "title"                      : user.get("title",[b''])[0].decode('utf-8'),
                       "proxyAddresses"             : [p.decode('utf-8') for p in user.get("proxyAddresses",[])],
                       "usertype"                   : "User"
                   }

            if self.warning_duplicate_mail_value:
                for testmail in [self.alternate_login_id_attr,'mail','proxyAddresses']:
                    if not testmail in user:
                        continue
                    for v in user[testmail]:
                        m = v.decode('utf-8').lower().split(':')[-1].strip()
                        if not m :
                            continue
                        if not m in dict_mail_dn:
                            dict_mail_dn[m] = {dn:[]}
                        if not dn in dict_mail_dn[m]:
                            dict_mail_dn[m][dn] = []
                        dict_mail_dn[m][dn].append(testmail)
     
            if self.callback_calculated_user != None:
                data = self.callback_calculated_user(sambaobj=self.samdb_loc,entry=user,result=data)
                SourceAnchor = data['SourceAnchor'] if data else None

            if not SourceAnchor:
                continue

            if not data:
                continue

            if self.callback_calculated_hashnt != None:
                hashnt = self.callback_calculated_hashnt(sambaobj=self.samdb_loc,entry=user,result=data,hashnt=hashnt)

            self.dict_id_hash[SourceAnchor]=hashnt

            self.all_dn[str(user["dn"])]=SourceAnchor
            self.dict_all_users_samba[SourceAnchor] = data

        for t in dict_mail_dn:
            if len(dict_mail_dn[t]) > 1:
                write_log_json_data('warning_duplicate_mail_value',{'mail':t,'list_conflicting_objects':dict_mail_dn[t]})

        if self.add_device:
            self.dict_all_device_samba={}

            result_computer = []
            for bdn_computer in self.basedn_computer:
                    result_computer.extend(self.samdb_loc.search(base=bdn_computer,  expression=r"(&(objectClass=computer)%s)" % self.custom_filter_computer))

            for device in result_computer:

                SourceAnchor = self.return_source_anchor(device)

                data = {
                            "SourceAnchor"               : SourceAnchor,
                            "onPremisesSamAccountName"   : device.get("sAMAccountName",[b''])[0].decode('utf-8'),
                            "onPremisesDistinguishedName": str(device["dn"]),
                            "dnsDomainName"              : self.domaine,
                            "displayName"                : device.get("sAMAccountName",[b''])[0].decode('utf-8').strip('$'),
                            "onPremiseSecurityIdentifier": base64.b64encode(device["objectSid"][0]).decode('utf-8'),
                            "userCertificate"            : [base64.b64encode(c).decode('utf-8') for c in device.get("userCertificate",[])],
                            "deviceTrustType"            : "ServerAd",
                            "deviceId"                   : base64.b64encode(device["objectGUID"][0]).decode('utf-8'),
                            "deviceOSType"               : device.get("operatingSystem",[b''])[0].decode('utf-8'),
                            "deviceOSVersion"            : device.get("operatingSystemVersion",[b''])[0].decode('utf-8'),
                            "usertype"                   : "Device"
                        }

                if self.callback_calculated_device != None:
                    data = self.callback_calculated_device(sambaobj=self.samdb_loc,entry=device,result=data)
                    SourceAnchor = data['SourceAnchor'] if data else None

                if not data:
                    continue

                if not SourceAnchor:
                    continue

                self.all_dn[str(device["dn"])]=SourceAnchor
                self.dict_all_device_samba[SourceAnchor] = data            


        self.dict_all_group_samba = {}


        result_group = []
        for bdn_group in self.basedn_group:
                result_group.extend(self.samdb_loc.search(base=bdn_group, expression=r"(&(objectClass=group)%s)" % self.custom_filter_group))

        for group in result_group:

            SourceAnchor = self.return_source_anchor(group)

            data = {
                           "SourceAnchor"               : SourceAnchor,
                           "onPremisesSamAccountName"   : group.get("sAMAccountName",[b''])[0].decode('utf-8'),
                           "onPremisesDistinguishedName": str(group["dn"]),
                           "dnsDomainName"              : self.domaine,
                           "displayName"                : group.get("sAMAccountName",[b''])[0].decode('utf-8'),
                           "groupMembers"               : [str(m) for m in group.get('member',[])],
                           "SecurityEnabled"            : group.get("grouptype",[b''])[0].decode('utf-8') in ['-2147483644','-2147483640','-2147483646'],
                           "usertype"                   : "Group",
                           "mail"                       : group.get("mail",[b''])[0].decode('utf-8'),
                           "proxyAddresses"             : [p.decode('utf-8') for p in group.get("proxyAddresses",[])],
                           "Description"                : group.get("description",[b''])[0].decode('utf-8'),
                       }

            if self.callback_calculated_group != None:
                data = self.callback_calculated_group(sambaobj=self.samdb_loc,entry=group,result=data)
                SourceAnchor = data['SourceAnchor'] if data else None

            if not data:
                continue

            if not SourceAnchor:
                continue

            self.all_dn[str(group["dn"])]=SourceAnchor
            self.dict_all_group_samba[SourceAnchor] = data

        for group in self.dict_all_group_samba:
            self.dict_all_group_samba[group]['groupMembers']=[self.all_dn[m] for m in self.dict_all_group_samba[group]['groupMembers'] if m in self.all_dn]
