#!/usr/bin/env python3
import os
import datetime
import sys
import json
import pickle
import hashlib
import time
import configparser
import traceback
import argparse
import uuid
from peewee import SqliteDatabase,CharField,Model,TextField,DateTimeField

if "__file__" in locals():
    sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

import libsync
from libsync import AdConnect,SambaInfo,write_log_json_data,logger,logging,generate_password

parser = argparse.ArgumentParser(description='Azure ad sync')
parser.add_argument('--conf', dest='azureconf', default='/etc/azureconf/azure.conf',help='path to conf file')
parser.add_argument('--service-mode', action=argparse.BooleanOptionalAction,dest='servicemode',help='Run the script in service mode',default=False)
parser.add_argument('--force', action=argparse.BooleanOptionalAction,dest='force',help='Force synchronization of all objects',default=False)
parser.add_argument('--dryrun', action=argparse.BooleanOptionalAction,dest='dryrun',help='simulate a send but does not actually perform the actions',default=None)
parser.add_argument('--trigger', dest='trigger', default=None,help='what started this run, written to the log (for example timer, ui, cli). Default: service in service mode, otherwise cli')
parser.add_argument('--max-deletions', dest='max_deletions', type=int, default=None,help='allow this many deletions in Entra for this run, instead of max_deletions from the configuration (default 10)')

args = parser.parse_args()

azureconf=args.azureconf
config = configparser.ConfigParser()
config.read(azureconf)

if config.has_option('common', 'folder_callback_python') and config.get('common', 'folder_callback_python'):
    sys.path.append(config.get('common', 'folder_callback_python'))
    from callbackaadsync import callback_calculated_user,callback_calculated_hashnt,callback_calculated_group,callback_calculated_device,callback_after_send_obj,callback_after_send_hashnt,callback_end_synchro
else:
    callback_after_send_obj = None
    callback_after_send_hashnt = None
    callback_end_synchro = None

db = SqliteDatabase(config.get('common', 'dbpath'))

if args.dryrun != None:
    dry_run=args.dryrun
else:
    dry_run = config.getboolean('common', 'dry_run')
    
logfile = '/var/log/azure_ad_sync'

synchronization_interval_service=60

if config.has_option('common', 'synchronization_interval_service'):
    synchronization_interval_service = config.getint('common', 'synchronization_interval_service')

if config.has_option('common', 'logfile'):
    logfile = config.get('common', 'logfile')

calculate_deletions_based_on_last_sync = False
if config.has_option('common', 'calculate_deletions_based_on_last_sync'):
    calculate_deletions_based_on_last_sync = config.getboolean('common', 'calculate_deletions_based_on_last_sync')

# A run that would delete more objects than this stops before it changes anything.
max_deletions = args.max_deletions
if max_deletions is None:
    max_deletions = config.getint('common', 'max_deletions', fallback=libsync.DEFAULT_MAX_DELETIONS)
if max_deletions < 0:
    raise ValueError('max_deletions must not be negative')

# Dry runs also go to the log file, so they appear in the run history. Every
# entry carries run_id and dry_run (see libsync.log_context) to tell them apart.
handlers = []
if logfile:
    try:
        handlers.append(logging.FileHandler(logfile))
    except PermissionError:
        # A dry run started without write access to the log still works, as before.
        if not dry_run:
            raise
if dry_run:
    handlers.append(logging.StreamHandler(sys.stdout))
if not handlers:
    handlers = [logging.StreamHandler(sys.stderr)]
logging.basicConfig(level=logging.WARNING, format='%(message)s', handlers=handlers, force=True)


class AzureObject(Model):
    sourceanchor = CharField(primary_key=True, index=True)
    object_type = CharField(null=True)
    last_data_send = TextField(null=True)
    last_data_send_date = DateTimeField(null=True)
    last_sha256_hashnt_send = TextField(null=True)
    last_send_hashnt_date = DateTimeField(null=True)

    class Meta:
        database = db

def hash_for_data(data):
    return hashlib.sha1(pickle.dumps(data)).hexdigest()

def check_deletion_limit(planned):
    """planned: {'user': [...], 'group': [...], 'device': [...]} of objects to delete in Entra.

    Above max_deletions, a real run stops before anything is sent or deleted, because the
    usual cause is a wrong filter or an incomplete answer from Samba, which would also
    damage group memberships. A dry run logs the error and goes on to list the deletions.
    """
    total = sum(len(objects) for objects in planned.values())
    if total <= max_deletions:
        return
    message = ('%s objects would be deleted in Entra, more than max_deletions = %s allows. ' % (total, max_deletions)
               + ('A real run would stop here without changing Entra.' if dry_run else 'Nothing was sent or deleted. ')
               + ('' if dry_run else 'Check the filters and a dry run; if the deletions are right, raise max_deletions '
                  'or run once with --max-deletions %s.' % total))
    write_log_json_data('error', dict({'action': 'deletion_limit', 'message': message, 'planned': total,
                                       'max_deletions': max_deletions}, **planned))
    if not dry_run:
        raise libsync.DeletionLimitExceeded(message)

def run_sync(force=False,from_db=False):

    global config
    global db

    global dry_run

    hash_synchronization = config.getboolean('common', 'hash_synchronization')

    sync_device = config.getboolean('common', 'sync_device')

    if dry_run:
        print('DRY RUN ON: the script will not perform any actions')

    azure = AdConnect(entra_aba_dir=config.get("common", "entra_aba_dir", fallback="/root/entra_aba"))
    azure.dry_run = dry_run
    azure.sync_device = sync_device
    if config.get('common', 'proxy'):
        azure.proxiesconf = {'http':config.get('common', 'proxy'),'https':config.get('common','proxy')}
    else:
        azure.proxiesconf = {}

    if config.has_option('common', 'verify'):
        if config.get('common', 'verify').lower() in ('true', '1'):
            azure.verify = True
        elif config.get('common', 'verify').lower() in ('false', '0'):
            azure.verify = False
        else:
            azure.verify = config.get('common', 'verify')
    else:
        azure.verify = True

    # Bound the wait for Entra permission propagation. Options left out keep the
    # default of waiting forever, which would hang a service cycle instead of
    # letting it fail, get logged and retry on the next interval.
    azure.retry = {}
    for option, keyword in (('token_retry_max', 'max_retries'),
                            ('token_retry_sleep', 'sleep_retry_time'),
                            ('token_retry_sleep_increment_by', 'sleep_increment_by'),
                            ('token_retry_sleep_multiplier', 'sleep_increment_multiplier')):
        if config.has_option('common', option):
            azure.retry[keyword] = config.getint('common', option)
    # Without a terminal nobody can interrupt an endless wait, and it would block every
    # later run, so scheduled runs give up after 10 attempts unless configured.
    if 'max_retries' not in azure.retry and not sys.stdin.isatty():
        azure.retry['max_retries'] = 10

    if config.has_option('common', 'entra_certificate_days'):
        azure.certificate_days = config.getint('common', 'entra_certificate_days')

    if config.has_option('common', 'tenant_id'):
        azure.tenant_id = config.get('common', 'tenant_id')

    if config.has_option('common', 'azureadname'):
        azure.domain = config.get('common', 'azureadname')

    if config.has_option('common', 'enable_single_sign_on'):
        enable_single_sign_on = config.getboolean('common', 'enable_single_sign_on')
    else:
        enable_single_sign_on = False

    basedn = None
    if config.has_option('common', 'basedn'):
        basedn = config.get('common', 'basedn')

    basedn_user = basedn
    if config.has_option('common', 'basedn_user'):
        basedn_user = config.get('common', 'basedn_user')

    basedn_group = basedn
    if config.has_option('common', 'basedn_group'):
        basedn_group = config.get('common', 'basedn_group')

    basedn_computer = basedn
    if config.has_option('common', 'basedn_computer'):
        basedn_computer = config.get('common', 'basedn_computer')

    custom_filter_user = None
    if config.has_option('common', 'custom_filter_user'):
        custom_filter_user = config.get('common', 'custom_filter_user')

    custom_filter_group = None
    if config.has_option('common', 'custom_filter_group'):
        custom_filter_group = config.get('common', 'custom_filter_group')

    custom_filter_computer = None
    if config.has_option('common', 'custom_filter_computer'):
        custom_filter_computer = config.get('common', 'custom_filter_computer')

    url = '/var/lib/samba/private/sam.ldb'
    if config.has_option('common', 'url'):
        url = config.get('common', 'url')

    user = None
    if config.has_option('common', 'user_ad'):
        user = config.get('common', 'user_ad')

    password = None
    if config.has_option('common', 'password_ad'):
        password = config.get('common', 'password_ad')

    pathsmbconf = "/etc/samba/smb.conf"
    if config.has_option('common', 'pathsmbconf'):
        pathsmbconf = config.get('common', 'pathsmbconf')

    #https://learn.microsoft.com/en-us/azure/active-directory/hybrid/connect/plan-connect-userprincipalname#alternate-login-id

    use_get_syncobjects = True
    if config.has_option('common', 'use_get_syncobjects'):
        use_get_syncobjects = config.getboolean('common', 'use_get_syncobjects')

    azure.use_get_syncobjects = use_get_syncobjects

    alternate_login_id_attr = "userPrincipalName"
    if config.has_option('common', 'alternate_login_id_attr'):
            alternate_login_id_attr = config.get('common', 'alternate_login_id_attr')


    smb = SambaInfo(smbconf=pathsmbconf,
            url=url,
            SourceAnchorAttr=config.get('common', 'SourceAnchorAttr'),
            basedn=basedn,
            custom_filter_user=custom_filter_user,
            custom_filter_group=custom_filter_group,
            custom_filter_computer=custom_filter_computer,
            alternate_login_id_attr=alternate_login_id_attr,
            basedn_user=basedn_user,
            basedn_group=basedn_group,
            basedn_computer=basedn_computer,
            user=user,
            password=password
        )
    if config.has_option('common', 'folder_callback_python') and config.get('common', 'folder_callback_python'):
        smb.callback_calculated_user   = callback_calculated_user
        smb.callback_calculated_hashnt = callback_calculated_hashnt
        smb.callback_calculated_group  = callback_calculated_group
        smb.callback_calculated_device = callback_calculated_device

    smb.write_msDSConsistencyGuid_if_empty = config.getboolean('common', 'write_msDSConsistencyGuid_if_empty')
    smb.use_msDSConsistencyGuid_if_exist = config.getboolean('common', 'use_msDSConsistencyGuid_if_exist')
    smb.dry_run = dry_run
    smb.add_device = sync_device

    if config.has_option('common', 'warning_duplicate_mail_value'):
        smb.warning_duplicate_mail_value = config.getboolean('common', 'warning_duplicate_mail_value')

    if not AzureObject.table_exists():
        db.create_tables([AzureObject])

    if AzureObject.select(AzureObject.sourceanchor).first() == None :
        # enable ad sync
        if dry_run or sys.stdin.isatty():
            azure.enable_ad_sync()
        elif not azure.ad_sync_enabled():
            raise RuntimeError('Directory synchronization is not enabled in the tenant. Enable it once with an '
                               'administrator sign-in: "Enable directory synchronization" on the page "Microsoft '
                               'Entra" of the interface, or run this script in a terminal.')
        write_log_json_data('enable_ad_sync',{"EnableDirSync":True})

        # enable password hash sync
        if hash_synchronization :
            azure.enable_password_hash_sync()
            write_log_json_data('enable_password_hash_sync',{"PasswordHashSync":True})


    if enable_single_sign_on:

        azure_ad_sso_user_exist = smb.azure_ad_sso_user_exist()
        azure_ad_sso_expire = False
        if azure_ad_sso_user_exist :
            azure_ad_sso_expire = smb.azure_ad_sso_user_expire()

        if (not azure_ad_sso_user_exist) or azure_ad_sso_expire:
            if dry_run:
                write_log_json_data(
                    'sso',
                    {
                        'create_account': not azure_ad_sso_user_exist,
                        'enable_sso_flag': not azure_ad_sso_user_exist,
                        'rotate_password': True,
                        'domain_name': smb.domaine
                    }
                )
            elif sys.stdin.isatty():
                random_password = generate_password()

                if not azure_ad_sso_user_exist:
                    azure.set_desktop_sso_enabled()
                    write_log_json_data('enable_sso', {"enable_sso": True})

                azure.set_desktop_sso(
                    domain_name=smb.domaine,
                    password=random_password
                )
                write_log_json_data('set_password_sso', {"domain_name": smb.domaine})

                if not azure_ad_sso_user_exist:
                    smb.create_azureadssoacc()

                smb.set_password_azureadssoacc(password=random_password)

            else:
                write_log_json_data('error', {'message': "The AZUREADSSOACC account password needs to be renewed. Please run the script interactively to perform this operation."})

    smb.generate_all_dict()

    if config.getboolean('common', 'do_delete'):
        
        if from_db:
            for u in AzureObject.select(AzureObject.sourceanchor,AzureObject.last_data_send).where(AzureObject.object_type=='user'):
                azure.dict_az_user[u.sourceanchor] = json.loads(u.last_data_send)
        else:
            azure.generate_all_dict()

        if (not use_get_syncobjects) or from_db:
            for g in AzureObject.select(AzureObject.sourceanchor,AzureObject.last_data_send).where(AzureObject.object_type=='group'):
                azure.dict_az_group[g.sourceanchor] = json.loads(g.last_data_send)
            if sync_device:
                for d in AzureObject.select(AzureObject.sourceanchor,AzureObject.last_data_send).where(AzureObject.object_type=='device'):
                    azure.dict_az_devices[d.sourceanchor] = json.loads(d.last_data_send)

        check_deletion_limit({
            'user': [u for u in azure.dict_az_user if u not in smb.dict_all_users_samba],
            'group': [g for g in azure.dict_az_group if g not in smb.dict_all_group_samba],
            'device': [d for d in azure.dict_az_devices if d not in smb.dict_all_device_samba] if sync_device else [],
        })

        # Delete user in azure and not found in samba
        for user in azure.dict_az_user:
            if not user in smb.dict_all_users_samba:
                try:
                    azure.delete_user(user)
                    write_log_json_data('delete',azure.dict_az_user[user])
                except:
                    write_log_json_data('error',{'sourceanchor':user,'action':'delete_user','traceback':traceback.format_exc(),'data_delete':azure.dict_az_user[user]})
                    continue
                if not dry_run:
                    AzureObject.delete().where(AzureObject.sourceanchor==user,AzureObject.object_type=='user').execute()


        # Delete group in azure and not found in samba
        for group in azure.dict_az_group:
            if not group in smb.dict_all_group_samba:
                try:
                    azure.delete_group(group)
                    write_log_json_data('delete',azure.dict_az_group[group])
                except:
                    write_log_json_data('error',{'sourceanchor':group,'action':'delete_group','traceback':traceback.format_exc(),'data_delete':azure.dict_az_group[group]})
                    continue
                if not dry_run:
                    AzureObject.delete().where(AzureObject.sourceanchor==group,AzureObject.object_type=='group').execute()

        # Delete device in azure and not found in samba
        if sync_device:
            for device in azure.dict_az_devices:
                if not device in smb.dict_all_device_samba:
                    try:
                        azure.delete_device(device)
                        write_log_json_data('delete',azure.dict_az_devices[device])
                    except:
                        write_log_json_data('error',{'sourceanchor':device,'action':'delete_device','traceback':traceback.format_exc(),'data_delete':azure.dict_az_devices[device]})
                        continue
                    if not dry_run:
                        AzureObject.delete().where(AzureObject.sourceanchor==device,AzureObject.object_type=='device').execute()

    dict_error={}

    send_user = False
    #create all user found samba
    for entry in smb.dict_all_users_samba:
        last_data =  AzureObject.select(AzureObject.last_data_send).where(AzureObject.sourceanchor==entry,AzureObject.object_type=='user').first()
        if force or (not last_data) or json.loads(last_data.last_data_send) != smb.dict_all_users_samba[entry] :
            try:
                azure.send_obj_to_az(smb.dict_all_users_samba[entry])
                write_log_json_data('send',smb.dict_all_users_samba[entry])
                send_user = True
            except:
                dict_error[entry]=None
                write_log_json_data('error',{'sourceanchor':entry,'action':'send_user','traceback':traceback.format_exc(),'data_send':smb.dict_all_users_samba[entry]})
                continue 
            if callback_after_send_obj != None :
                callback_after_send_obj(sambaobj=smb.samdb_loc,az=azure.az,entry=entry,dry_run=dry_run,last_send=last_data.last_data_send if last_data else {})
            if not dry_run:
                if not last_data:
                    AzureObject.insert(sourceanchor=entry,object_type='user',last_data_send =json.dumps(smb.dict_all_users_samba[entry]),last_data_send_date = datetime.datetime.now()).execute()
                else:
                    AzureObject.update(last_data_send =json.dumps(smb.dict_all_users_samba[entry]),last_data_send_date = datetime.datetime.now()).where(AzureObject.sourceanchor==entry).execute()

    if sync_device:
        if config.getboolean('common', 'create_service_connection_point'):
            if not smb.check_service_connection_point_existe():
                azure.connect()
                write_log_json_data('write_service_connection_point',{"write_service_connection_point":True})
                if not dry_run:
                    smb.write_service_connection_point(azure.tenant_id,config.get('common', 'azureadname'))
            
        #create all device found samba (experimental)
        for entry in smb.dict_all_device_samba:
            last_data =  AzureObject.select(AzureObject.last_data_send).where(AzureObject.sourceanchor==entry,AzureObject.object_type=='device').first()
            if force or (not last_data) or json.loads(last_data.last_data_send) != smb.dict_all_device_samba[entry] :
                try:
                    azure.send_obj_to_az(smb.dict_all_device_samba[entry])
                    write_log_json_data('send',smb.dict_all_device_samba[entry])
                except:
                    dict_error[entry]=None
                    write_log_json_data('error',{'sourceanchor':entry,'action':'send_device','traceback':traceback.format_exc(),'data_send':smb.dict_all_device_samba[entry]})
                    continue
                if callback_after_send_obj != None :
                    callback_after_send_obj(sambaobj=smb.samdb_loc,az=azure.az,entry=entry,dry_run=dry_run,last_send=last_data.last_data_send if last_data else {})
                if not dry_run:
                    if not last_data:
                        AzureObject.insert(sourceanchor=entry,object_type='device',last_data_send =json.dumps(smb.dict_all_device_samba[entry]),last_data_send_date = datetime.datetime.now()).execute()
                    else:
                        AzureObject.update(last_data_send =json.dumps(smb.dict_all_device_samba[entry]),last_data_send_date = datetime.datetime.now()).where(AzureObject.sourceanchor==entry).execute()        

    #create all group found samba
    list_nested_group = {}
    list_group_create = {}

    for entry in smb.dict_all_group_samba:
        if not AzureObject.select(AzureObject.sourceanchor).where(AzureObject.sourceanchor==entry,AzureObject.object_type=='group').first():
            list_group_create[entry] = None

    for entry in smb.dict_all_group_samba:
        last_data =  AzureObject.select(AzureObject.last_data_send).where(AzureObject.sourceanchor==entry,AzureObject.object_type=='group').first()
        if force or (not last_data) or json.loads(last_data.last_data_send) != smb.dict_all_group_samba[entry] :
            try:
                azure.send_obj_to_az(smb.dict_all_group_samba[entry])
                write_log_json_data('send',smb.dict_all_group_samba[entry])
            except:
                dict_error[entry]=None
                write_log_json_data('error',{'sourceanchor':entry,'action':'send_group','traceback':traceback.format_exc(),'data_send':smb.dict_all_group_samba[entry]})
                continue

            if callback_after_send_obj != None :
                callback_after_send_obj(sambaobj=smb.samdb_loc,az=azure.az,entry=entry,dry_run=dry_run,last_send=last_data.last_data_send if last_data else {})
            if [g for g in smb.dict_all_group_samba[entry]['groupMembers'] if g in dict_error]:
                continue

            if dry_run:
                continue

            for g in smb.dict_all_group_samba[entry]["groupMembers"]:
                if g in list_group_create:
                    list_nested_group[entry] = None

            if entry in list_nested_group:
                continue

            if not dry_run:
                if not last_data:
                    AzureObject.insert(sourceanchor=entry,object_type='group',last_data_send =json.dumps(smb.dict_all_group_samba[entry]),last_data_send_date = datetime.datetime.now()).execute()
                else:
                    AzureObject.update(last_data_send =json.dumps(smb.dict_all_group_samba[entry]),last_data_send_date = datetime.datetime.now()).where(AzureObject.sourceanchor==entry).execute()

    already_wait = False
    if list_nested_group:
        print('New group with nested detected wait 30s for send again')
        time.sleep(30)
        already_wait = True
        for entry in list_nested_group:
            try:
                azure.send_obj_to_az(smb.dict_all_group_samba[entry])
                write_log_json_data('send',smb.dict_all_group_samba[entry])
                last_data =  AzureObject.select(AzureObject.last_data_send).where(AzureObject.sourceanchor==entry,AzureObject.object_type=='group').first()
                if not last_data:
                    AzureObject.insert(sourceanchor=entry,object_type='group',last_data_send =json.dumps(smb.dict_all_group_samba[entry]),last_data_send_date = datetime.datetime.now()).execute()
                else:
                    AzureObject.update(last_data_send =json.dumps(smb.dict_all_group_samba[entry]),last_data_send_date = datetime.datetime.now()).where(AzureObject.sourceanchor==entry).execute()
            except:
                write_log_json_data('error',{'sourceanchor':entry,'action':'send_group','traceback':traceback.format_exc(),'data_send':smb.dict_all_group_samba[entry]})
                continue


    if not send_user:
        already_wait = True

    #send all_password
    if hash_synchronization:
        for entry in smb.dict_id_hash :
            sha2password= hash_for_data(smb.dict_id_hash[entry])
            last_data =  AzureObject.select(AzureObject.last_sha256_hashnt_send).where(AzureObject.sourceanchor==entry,AzureObject.object_type=='user').first()
            if force or (not last_data) or last_data.last_sha256_hashnt_send != sha2password :
                # Microsoft is very slow between sending the account and sending the password
                try:
                    azure.send_hashnt(smb.dict_id_hash[entry],entry)
                    write_log_json_data('send_nthash',{'SourceAnchor':entry,'onPremisesSamAccountName':smb.dict_all_users_samba[entry]['onPremisesSamAccountName'],'nthash':'XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX'})
                except Exception as e:
                    if "Result" in str(e):
                        if not already_wait:
                            print('Fail, we may be a little too fast for microsoft, we will wait and try again ...' )
                            time.sleep(30)
                            already_wait = True
                        try:
                            azure.send_hashnt(smb.dict_id_hash[entry],entry)
                            write_log_json_data('send_nthash',{'SourceAnchor':entry,'onPremisesSamAccountName':smb.dict_all_users_samba[entry]['onPremisesSamAccountName'],'nthash':'XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX'})
                        except Exception as e:
                            write_log_json_data('error',{'sourceanchor':entry,'action':'send_hashnt','traceback':traceback.format_exc(),'data_send_hashnt':{'SourceAnchor':entry,'onPremisesSamAccountName':smb.dict_all_users_samba[entry]['onPremisesSamAccountName'],'nthash':'XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX'}})
                            if "Result" in str(e):
                                print('\n\nMaybe the user was manually deleted online? Run a force sync again to resend them... (use --force)\n\n')
                            continue

                    else:
                        write_log_json_data('error',{'sourceanchor':entry,'action':'send_hashnt','traceback':traceback.format_exc(),'data_send_hashnt':{'SourceAnchor':entry,'onPremisesSamAccountName':smb.dict_all_users_samba[entry]['onPremisesSamAccountName'],'nthash':'XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX'}})
                        continue

                if callback_after_send_hashnt != None:
                    callback_after_send_hashnt(sambaobj=smb.samdb_loc,az=azure.az,SourceAnchor=entry,hashnt=smb.dict_id_hash[entry],dry_run=dry_run)
                if not dry_run:
                    AzureObject.update(last_sha256_hashnt_send = sha2password,last_send_hashnt_date = datetime.datetime.now()).where(AzureObject.sourceanchor==entry).execute()

    if callback_end_synchro != None:
        callback_end_synchro(sambaobj=smb.samdb_loc,az=azure.az,dry_run=dry_run)

# Only one run at a time: a second run started while one is in progress (for
# example a manual run during a timer run) is skipped and exits with EXIT_LOCKED.
lockfile = config.get('common', 'lockfile', fallback=config.get('common', 'dbpath') + '.lock')
EXIT_LOCKED = 75

trigger = args.trigger or ('service' if args.servicemode else 'cli')

def run_mode():
    if dry_run:
        return 'preview'
    if args.force:
        return 'full'
    return 'delta'

def run_once():
    """Run one synchronization under the lock, framed by run_start and run_end log entries.

    Returns False if another run holds the lock, True otherwise. Re-raises errors
    of the synchronization itself, after logging them and run_end.
    """
    libsync.log_context.clear()
    libsync.log_context.update({'run_id': str(uuid.uuid4()), 'dry_run': dry_run})
    libsync.log_counters.clear()
    info = {'trigger': trigger, 'mode': run_mode(), 'force': bool(args.force), 'dry_run': dry_run,
            'deletions_from_last_sync': calculate_deletions_based_on_last_sync, 'pid': os.getpid()}

    lock = libsync.acquire_run_lock(lockfile)
    if lock is None:
        write_log_json_data('run_skipped', dict(info, reason='another run is in progress', lockfile=lockfile))
        return False
    try:
        write_log_json_data('run_start', info)
        # Copy of the configuration without secrets, for the interface.
        try:
            from ui.core import view
            view.write(azureconf)
        except Exception as e:
            write_log_json_data('interface_copy_failed', {'error': '%s: %s' % (type(e).__name__, e)})
        start = time.monotonic()
        # Lets the interface show when the Entra certificate expires without root access.
        try:
            write_log_json_data('entra_certificate', libsync.certificate_status(
                config.get("common", "entra_aba_dir", fallback="/root/entra_aba")))
        except Exception as e:
            write_log_json_data('entra_certificate', {'error': '%s: %s' % (type(e).__name__, e)})
        status = 'success'
        try:
            run_sync(force=args.force,from_db=calculate_deletions_based_on_last_sync)
        except libsync.DeletionLimitExceeded:
            status = 'failed'       # already logged, with the objects concerned
            raise
        except:
            status = 'failed'
            write_log_json_data("error",traceback.format_exc())
            raise
        finally:
            counts = dict(libsync.log_counters)
            counts.pop('run_start', None)
            write_log_json_data('run_end', dict(info, status=status, duration_seconds=round(time.monotonic() - start, 1), counts=counts))
        return True
    finally:
        lock.close()

if __name__ == '__main__':
    while True:
        try:
            ran = run_once()
        except:
            if not args.servicemode :
                raise
            ran = True
        if not args.servicemode :
            if not ran:
                print('Another synchronization is in progress (lock %s), skipped.' % lockfile, file=sys.stderr)
                db.close()
                sys.exit(EXIT_LOCKED)
            break
        calculate_deletions_based_on_last_sync = True
        time.sleep(synchronization_interval_service)

db.close()
