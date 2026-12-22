# Notes

If you use this script and it works correctly - please do not be lazy to put a star. This motivates me very much to develop my product. If you lack some functions, write about it. I will try to add them if they fit into the product concept.

> [!IMPORTANT]
> Microsoft has announced the migration from Entra Connect Sync to Entra Cloud Sync:
> https://learn.microsoft.com/en-us/entra/fundamentals/whats-new#upcoming-change---migrate-from-microsoft-entra-connect-sync-to-microsoft-entra-cloud-sync
>
> I have no contact at Microsoft and no visibility into the future of the undocumented APIs used by this project. If you have contacts at Microsoft or relevant information, please get in touch.

# Install notes

On Debian 13, dependencies can be installed directly from the official repositories.

```
apt-get install git
git clone --recurse-submodules https://github.com/tranquilit/AzureADConnect_Samba4.git /opt/sync-azure
mkdir /etc/azureconf/
cp -f /opt/sync-azure/azure.conf.exemple /etc/azureconf/azure.conf
apt-get install -y python3-samba python3-ldb python3-peewee python3-passlib python3-xmltodict python3-requests python3-msal python3-cryptography python3-jwt
```


For Debian 12 or older Python packages, use a virtual environment with access to system-installed modules (including Samba/LDB):

```
apt-get install -y python3-venv
python3 -m venv --system-site-packages /opt/sync-azure/.venv
/opt/sync-azure/.venv/bin/python -m pip install -r /opt/sync-azure/requirements.txt
/opt/sync-azure/.venv/bin/python -m pip install -r /opt/sync-azure/AADInternals_python/requirements.txt
```

 - Configure /etc/azureconf/azure.conf

Use the launcher below (it selects the virtualenv when present, otherwise system Python):

```
/opt/sync-azure/run_sync.sh
```

The script sends all users and groups a first time and then only sends what has been modified since the last send during the next launch. (delta)

To force a send from all again, use --force (force sync) :

```
/opt/sync-azure/run_sync.sh --force
```

&#x1F4A1; Once your first full sync has taken place, it's worth changing this setting to True to make the script run much faster. 
This makes it possible to calculate deletions based on the last send and therefore no longer query Microsoft servers at each launch.

```
calculate_deletions_based_on_last_sync=True
```

# Protection against accidental deletions

A wrong filter or an incomplete answer from Samba makes objects look deleted. With `do_delete=True`, a run therefore counts all pending deletions of users, groups and devices first. If there are more than `max_deletions` (default 10), the run fails before it sends or deletes anything:

```
max_deletions = 10
```

`0` allows no deletion at all. The log then has an entry of type `error` with the action `deletion_limit` and the objects concerned. No changes, including new passwords, reach Entra until this is resolved, so look at failed runs. A dry run logs the same error and still lists every deletion. If the deletions are right, allow them for one run:

```
/opt/sync-azure/run_sync.sh --max-deletions 40
```

A dry run (`--dryrun`, or `dry_run=True`) does not change Entra: it also does not set up the application, renew its certificate, enable directory synchronization or change the single sign-on password.

# Desktop interface and scheduled runs (Debian 13)

`run_ui.sh` starts a desktop program to change the configuration step by step, start runs and look at past runs and synchronized objects. Runs are scheduled by a systemd timer instead of cron or `--service-mode`.

Install, as root, after the installation steps above and with your `azure.conf` in place:

```
/opt/sync-azure/deploy/install.sh --user ADMIN --move-state
```

This installs the Debian packages (PySide6 included), creates the group `entrasync` and adds `ADMIN` to it, makes the log and the state database readable for that group (`--move-state` moves the database from `/root` to `/var/lib/entra-sync` and updates `dbpath`; it refuses if both files exist), makes the configuration readable for root only, and installs:

* `entra-sync@.service` with the instances `timer`, `delta`, `full` (`--force`) and `preview` (`--dryrun`), and `entra-sync.timer`, which starts a delta run every 30 minutes
* a polkit rule that lets members of `entrasync` start `entra-sync@delta|full|preview.service` without a password
* a logrotate rule for the log, and a menu entry "Samba Sync Manager"

The configuration holds the password of an account that can read all password hashes. Opening or saving it, listing OUs and testing the connection therefore run `ui/helper.py` as root through `pkexec`, which asks for your password. The other pages use a copy without passwords, proxy credentials and comments, `/var/lib/entra-sync/view-….conf`. `install.sh`, every run and every save in the interface update it.

A run that is still active after 4 hours is ended (`TimeoutStartSec` in `entra-sync@.service`), so that a hanging run cannot stop synchronization for good. For a very large first synchronization, raise it with `systemctl edit entra-sync@.service` or do that run in a terminal.

The timer is not enabled by the installation. Enable it once no other host or cron job synchronizes the tenant:

```
systemctl enable --now entra-sync.timer
```

`install.sh --enable-timer` does the same, unless it finds a cron job or another service that still starts `run_sync`.

## Microsoft Entra tasks in the interface

The page "Microsoft Entra" shows the application identity (from the last run's log) and runs, as root, the tasks that need an administrator sign-in or the certificate: set up the application identity, verify, renew the certificate, enable directory synchronization in the tenant (once, before the first run) and renew the seamless single sign-on password (every 30 days while it is enabled). Sign-in uses a device code: the interface shows the code and opens the sign-in page. The same tasks work in a terminal:

```
python3 -m ui.entra_actions verify /etc/azureconf/azure.conf
```

In "Configuration", step "Connect to Samba", "Test connection" checks the connection with the entered values, counts the users, groups and computers the current filters find and checks that a password hash can be read (on a member server this needs the right to replicate directory changes).

## Entra certificate: validity, renewal and recovery

The synchronization signs in to Microsoft Entra as the application "Samba4-Python-Entra-Sync" with a self-signed certificate kept in `entra_aba_dir`. New certificates are valid for `entra_certificate_days` days (7 to 365, default 90):

```
entra_certificate_days = 90
```

Each run renews the certificate when a third of that validity is left, at most 30 days before it expires; the interface warns at half of that, at most 14 days. A changed validity applies to the next certificate.

Renewal proves possession of the current key, so an expired certificate cannot be renewed by a run. "Recover expired certificate" on the page "Microsoft Entra" (or `python3 -m ui.entra_actions recover-certificate /etc/azureconf/azure.conf`) then registers a new certificate on the existing application with an administrator's device-code sign-in. It replaces the application's certificates in Entra, so it refuses to run while another certificate of the application is still valid; the synchronized objects are not touched.

## Offline installation (Debian 13)

For a host without internet access, build an installation bundle on any
Debian 13 (amd64) machine that has internet access, as root:

```
apt install mmdebstrap dpkg-dev git
git clone --recurse-submodules -b claude/entra-connect-ui https://github.com/TenOfNine/EntraConnect_Samba4.git /root/ssm-src
/root/ssm-src/deploy/offline/build-bundle.sh /root/ssm-out
```

The archive in `/root/ssm-out` (about 130 MB) contains the program files with
submodules, all Debian packages needed including their dependencies, and
`install-offline.sh`. Copy it to the target host together with the `.sha256`
file, then as root:

```
sha256sum -c samba-sync-manager-offline-*.tar.gz.sha256
tar -xzf samba-sync-manager-offline-*.tar.gz
cd samba-sync-manager-offline-*/
./install-offline.sh --user ADMIN --move-state
```

`install-offline.sh` uses the bundle as its only package source, copies the
program to `/opt/sync-azure` (an existing directory is moved aside) and runs
`deploy/install.sh`. `/etc/azureconf/azure.conf` must exist before.

## Moving to a new host

1. Stop synchronization on the old host (cron job, service or timer). Two hosts must never synchronize the same tenant at the same time.
2. Copy from the old host: `/etc/azureconf/azure.conf`, the certificate directory (`entra_aba_dir`, default `/root/entra_aba`), the state database (`dbpath`, default `/root/last_send_azuread.db`), the callback directory if you use one, and optionally the log (`/var/log/azure_ad_sync`) to keep the run history. Without the state database the first run sends everything again (from the timer or the interface this needs directory synchronization to be enabled in the tenant, as it is when you replace a host); with `calculate_deletions_based_on_last_sync=True` it also cannot calculate deletions.
3. Install as described above, then start a preview run from the interface (or `systemctl start entra-sync@preview.service`) and check its entries in History.
4. Enable the timer.

# Warning

* Please note that this project uses Microsoft APIs not officially documented. Microsoft may break compatibility at any time

* userPrincipalName is used for the email address (add alternate_login_id_attr=mail in azure.conf to use the mail attribute instead of the userPrincipalName attribute ) [1]

* "password writeback" not supported

* User and group management only (device optional)

[1] https://learn.microsoft.com/en-us/azure/active-directory/hybrid/connect/plan-connect-userprincipalname#alternate-login-id

# sourceanchor

The default sourceanchor in azure.conf.exemple is the objectGUID with msDSConsistencyGuid! read : https://learn.microsoft.com/en-us/azure/active-directory/hybrid/plan-connect-design-concepts#using-ms-ds-consistencyguid-as-sourceanchor

You can run the script on a previous installation but you have to pay attention to the previous configuration of your azure ad connect (sourceanchor)

> **&#x26A0;&#xFE0F;Warning**
> If "sourceanchor" changes, it will initiate object deletions and then object recreations. You must therefore choose your sourceanchor well and not change it

A dry_run mode allows you to run the script without making any changes

# advanced configuration

## using specific basedn

You can specify a specific basedn for search in samba:

```
basedn = OU=TEST,DC=MYDOMAIN,DC=LAN
```

OR a base dn for each type of object:

```
basedn_user     = OU=USER,DC=MYDOMAIN,DC=LAN
basedn_group    = OU=GROUP,DC=MYDOMAIN,DC=LAN
basedn_computer = OU=COMPUTER,DC=MYDOMAIN,DC=LAN
```

For precisely several bases dn, separate them with | 

```
basedn_user     = OU=USER,DC=MYDOMAIN,DC=LAN|OU=USER2,DC=MYDOMAIN,DC=LAN
```

## custom filter for search

You can specify a specific custom ldap filter for search in samba:

```
custom_filter_user     = (memberof:1.2.840.113556.1.4.1941:=CN=group_users,OU=Groupe,DC=mydomain,DC=lan)
custom_filter_group    = (memberof:1.2.840.113556.1.4.1941:=CN=group_groups,OU=Groupe,DC=mydomain,DC=lan)
custom_filter_computer = (memberof:1.2.840.113556.1.4.1941:=CN=group_computers,OU=Groupe,DC=mydomain,DC=lan)
```

## Do not use userPrincipalName as login

You can specify which attribute should be used as login. Please note this must be an email address. Use alternate_login_id_attr


```
alternate_login_id_attr = mail
```

Mode not recommended, it will cause problems with sso mode because the email is not a login in the kerberos sense.

## other settings

* entra_aba_dir :

Specifies the directory holding the PFX application identity (no administrator access token or refresh token is saved there). Defaults to `/root/entra_aba`.

```
entra_aba_dir = /root/entra_aba
```

* dbpath :


specifies where the db that stores the state of the last scan will be stored:

```
dbpath = /root/last_send_azuread.db
```

* calculate_deletions_based_on_last_sync :

calculate deletions based on local last sync, does not list the users, groups and devices of the Azure AD to calculate the necessary deletion and will make the comparison with the last send of the script. Much faster mode 

```
calculate_deletions_based_on_last_sync=True
```

## Samba configuration

You can add pathsmbconf and url parameters in the configuration file. 
If you are using a samba version of the distribution this should not be necessary.

```
url         = /usr/local/samba/private/sam.ldb
pathsmbconf = /usr/local/samba/lib/smb.conf
```

## Use Python callback to modify the calculated result of the script

Copy callback_template:

```
cp -r /opt/sync-azure/callback_template /root/callbackaad
```

add option in config file : 

```
folder_callback_python = /root/callbackaad
```

Now edit /root/callbackaad/callbackaadsync.py (do not change the file name)

Exemple: 

```
def callback_calculated_user(sambaobj=None,entry=None,result=None):
    result['company'] = "MY ENTERPRISE"
    return result
```

In this example we force the company entry "MY ENTERPRISE" on all user entries

- sambaobj is the already instantiated samdb object, it can be used to do searches

- Entry is user entry returned by samdb

- result is resultcalculated by the script so you can modify it

The function returns the result modify, if the function returns None, the user will be skipped from the sync

## Use Python callback to run code after sending

In certain cases we want to execute code in addition to sending it to Azure AD

Exemple: Send an email, Enter something into a database, Perform additional actions in Azure AD.

In this case you can use: callback_after_send_obj and callback_after_send_hashnt

A final callback is called at the end of the sync with callback_end_synchro

## Run the project on a member machine (non-domain controller)

The machine must have samba installed. (Many samba libraries are required)

Add in azure.conf add :

```
url=ldap://srvads.ad.lan:389
user_ad=administrator
password_ad=password
```
The specified account must have permission to replicate passwords.

This operating mode also works with a Microsoft active directory.


# compatibility


The first version of this project used the "objectsid" string as "sourceanchor", this mode now corresponds to an "objectSID_str" as sourceanchor in the ini file, this mode does not exist with azure ad microsoft, so it should no longer be used.

# Frequent problems and questions

## Access to Azure Active Directory has been denied

If the script crashes with this message:

```
  File "/opt/sync-azure/AADInternals_python/AADInternals.py", line 596, in xml_to_result
    raise Exception(dataxml["s:Envelope"]["s:Body"]['s:Fault']['s:Reason']['s:Text']['#text'])
Exception: Access to Azure Active Directory has been denied. Contact Technical Support.

```

Check that the PFX application identity has the required Microsoft Entra permissions and that `entra_aba_dir` points to the correct certificate directory.

## Log parsing

The logs are stored in JSON format and, by default, they are stored here: /var/log/azure_ad_sync.

You can, for example, parse them with jq:

```
cat /var/log/azure_ad_sync | jq 'select(.type == "send_nthash") |  .timestamp, .data.onPremisesSamAccountName '
```

```
cat /var/log/azure_ad_sync | jq 'select(.data.onPremisesSamAccountName == "luke.skywalker") '
```

```
cat /var/log/azure_ad_sync | jq 'select(.data.onPremisesSamAccountName == "luke.skywalker") |  .timestamp, .type '
```


## Runs in the log and overlapping runs

Each run writes a `run_start` and a `run_end` entry. All entries of one run carry the same `run_id` and a `dry_run` flag, so dry runs (which now also go to the log file) can be told apart from real ones. `run_end` holds the status, the duration and the number of entries per type.

```
cat /var/log/azure_ad_sync | jq 'select(.type == "run_end") | .timestamp, .data.mode, .data.status, .data.counts'
```

Use `--trigger` to record what started a run (for example `timer`). Default: `service` in service mode, otherwise `cli`.

Only one run can be active at a time. A second run logs `run_skipped` and exits with code 75. The lock file defaults to the db path with `.lock` appended:

```
lockfile = /root/last_send_azuread.db.lock
```

## SSLError (SSLCertVerificationError)

If the script crashes with this message:

```
SSLError(SSLCertVerificationError(1, '[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to get local issuer certificate (_ssl.c:992)')
```

Certainly you have a firewall that performs SSL inspection.

Add in azure.conf : 

```
verify=/root/ca.crt
```

/root/ca.crt is the firewall certificate


## Duplicate Attribute resiliency 

You can sometimes with this kind of message:

```
INFO:root:{"type": "warning_duplicate_mail_value", "timestamp": "2024-11-11 14:31:04.764566", "data": {"mail": "chewbacca@testoutlook.mail.onmicrosoft.com", "list_conflicting_objects": {"CN=chewie,CN=Users,DC=mydomain,DC=lan": ["proxyAddresses"], "CN=chewbacca,CN=Users,DC=mydomain,DC=lan": ["userPrincipalName"]}}}
```

or 

```
This object has been updated in your Azure Active Directory, but with some modified properties, because the following attributes are associated with another object [ProxyAddresses <pii>SMTP:chewie@testoutlook.mail.onmicrosoft.com</pii>;]. Please refer to https://aka.ms/duplicateattributeresiliency for steps on how to resolve this issue.
```

This means that two different accounts have the same email address.

In Active directory : Either by the userPrincipalName attribute, by email or by the proxyAddresses attribute

Sometimes the duplicate is in your active directory and you can identify duplicate objects with "warning_duplicate_mail_value" in logs.

If the duplicate is not in your active directory this means that the duplicate is present in "entra id" with an account not synchronized with the active directory.

When you have resolved the conflicts it may sometimes be necessary to force a synchronization with:

```
/opt/sync-azure/run_sync.sh --force
```

## When you have an existing tenant

The explanation here applies to this project :

https://learn.microsoft.com/en-us/entra/identity/hybrid/connect/how-to-connect-install-existing-tenant

### Case Azure Administrator Sync

Synchronization does not work with an "entra id" administrator account :

see: https://learn.microsoft.com/en-us/entra/identity/hybrid/connect/how-to-connect-install-existing-tenant#admin-role-considerations

* Remove administrator rights from the account in Azure.
* Start synchronization
* The account should now go to “local sync enabled”
* You can now restore the rights previously removed
* The account is now recognized as a synchronized local account, synchronization works again.

