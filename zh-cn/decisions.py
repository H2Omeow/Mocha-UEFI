"""The decisions of build.py: what is left out, and which text stands where the English of 15035 and the Chinese of 15063 do not fit together.
Found by comparing all 27,000 texts of the files that differ; the texts themselves are Microsoft's."""
import re

import rsrcw
from pe import dialog

BUILD, PACK_BUILD = 15035, 15063


class Word:
    def __init__(self, name): self.name = name
    def __repr__(self): return self.name


class Number:
    """The Chinese text of another number: 15063 has moved it."""
    def __init__(self, of): self.of = of


ENGLISH, RT = Word('ENGLISH'), Word('RT')                       # the text of 15035; the text of the same number in the Chinese Windows RT 8.0


# ---- files that are left out ----------------------------------------------------------------------------
LEAVE = [
    (r'/Windows/(Boot|System32/Boot)/|/winload\.\w+\.mui$', 'boot programs, used before Windows runs'),
    (r'\.mfl$', 'descriptions of WMI classes; they would have to be compiled'),
    (r'\.(cat|mum)$', 'catalogs of the component store'),
    (r'\.vbs$', 'scripts are programs'),
    (r'\.rtf$', 'licence, privacy and credits texts belong to the version'),
    (r'/Microsoft\.MicrosoftEdge_[^/]+/en-US/assets/flags\.htm$', 'the page about:flags is built differently in 15063')]
NO_MUI_RESOURCE = {'aadtb.dll.mui'}                             # one message table; compared by hand, fits


def leave(path):
    return next((why for pattern, why in LEAVE if re.search(pattern, path, re.I)), None)


BY_NUMBER = [f'/Windows/Help/mui/0409/{n}' for n in ('cliconf.chm', 'mmc.CHM', 'msdasc.chm', 'odbcinst.chm', 'sqlsodbc.chm', 'sqlsoldb.chm')] + [
    '/Windows/System32/slmgr/0409/slmgr.ini', '/Windows/System32/winrm/0409/winrm.ini']


# ---- texts of .mui files --------------------------------------------------------------------------------
def many(rule, *numbers):
    return dict.fromkeys(numbers, rule)


def preview(edition, *numbers):
    """15063 is a finished version, 15035 a preview: Microsoft's Chinese name of the edition, and the words that the preview adds"""
    return many(f'Windows 10 {edition} Insider Preview', *numbers)


TEXTS = {
    # 15035 only: the texts are still those of Windows 8, in the same place
    ('ActionCenterCPL.dll', 'string'): {71: RT, **many(ENGLISH, 46, 571)},                      # 46, 571: names, "SmartScreen"
    ('AppXDeploymentClient.dll', 'message'): {2952790317: RT},
    ('hcproviders.dll', 'string'): many(RT, 1000, 1001, 1002, 1010, 1020, 1021, 1300, 1301, 1302),
    ('shell32.dll', 'string'): many(RT, 24393, 25290, 25304, 25330, 25359),
    ('wer.dll', 'string'): {**many(RT, *range(295, 303)), **many(ENGLISH, 303, 304)},
    # 15035 only, and no Chinese anywhere
    ('lpasvc.dll', 'string'): many(ENGLISH, 1002, 1003, 1004),
    ('psr.exe', 'string'): many(ENGLISH, 1750),
    # one number, two meanings
    ('AppXDeploymentServer.dll', 'message'): many(ENGLISH, 2952797716),
    ('twinui.dll', 'string'): many(ENGLISH, 13639, 13640, 13641, 13642),
    ('mferror.dll', 'message'): {3222123442: ENGLISH, 3222123443: Number(3222123442), 3222123444: Number(3222123443)},
    ('dwmcore.dll', 'message'): many(ENGLISH, 3489660957, 3489660958),
    ('AudioSrv.dll', 'string'): many(ENGLISH, 431, 432, 433),
    ('edgehtml.dll', 'string'): many(ENGLISH, 10601),
    ('UpgradeResultsUI.exe', 'string'): many(ENGLISH, 52, 53),
    ('basebrd.dll', 'string'): {
        **preview('家庭版', 272, 273), **preview('家庭中文版', 284, 285), **preview('家庭版 N', 286, 287), **preview('家庭单语言版', 288, 289),
        **preview('企业版', 314, 315), **preview('企业版 N', 318, 319), **preview('专业版', 332, 333, 378, 379, 380, 381), **preview('专业版 N', 334, 335),
        **many(ENGLISH, 293, 326, 327, 328, 329, 364, 365)}}


# ---- other resources of .mui files: (data of 15035, {(type, name): data} of 15063, the same of RT) -> data -------------
def _english(ours, theirs, rt):
    """English"""
    return ours


def _home_page_dialog(ours, theirs, rt):
    """one line of the dialog from Windows RT 8.0"""
    x, line = dialog(theirs[5, 4384]), next(i for i in dialog(rt[5, 4384])['items'] if i[0] == 10502)
    for item in x['items']:
        if item[0] == 10502:                                    # 15063 has given this button another meaning
            item[2] = line[2]
    return rsrcw.put_dialog(x)


def _hardware_page(ours, theirs, rt):
    """without the four controls that 15035 does not have"""
    x = dialog(theirs[5, 2000])
    x['items'] = x['items'][:4]
    if [(i[0], i[1]) for i in x['items']] != [(i[0], i[1]) for i in dialog(ours)['items']]:
        raise ValueError('hardware page')
    return rsrcw.put_dialog(x)


def _offline_page(ours, theirs, rt):
    """without the lines of script that only the program of 15063 understands"""
    page = theirs['HTML' if ('HTML', 'OFFLINE_HTML.HTML') in theirs else 23, 'OFFLINE_HTML.HTML'].decode('utf-16')
    new, n = re.subn(r"[ \t]*if \('@@AllowRun@@' == 'false'\) \{\r?\n.*?\r?\n[ \t]*\}\r?\n(\r?\n)?", '', page, flags=re.S)
    if n != 1 or '@@AllowRun@@' in new:
        raise ValueError('offline page')
    return b'\xff\xfe' + new.encode('utf-16le')


RESOURCES = {
    ('ieframe.dll', 'DIALOG', 4384): _home_page_dialog,
    ('sysdm.cpl', 'DIALOG', 2000): _hardware_page,
    ('smartscreen.exe', 'HTML', 'OFFLINE_HTML'): _offline_page,
    ('KernelBase.dll', 'MOFDATA', 'MOFRESOURCENAME'): _english,
    ('energy.dll', 'HTML', 'IDR_XML_SLEEPSTUDY_TRANSFORM'): _english,
    ('energy.dll', 'HTML', 'IDR_XML_SLEEPSTUDY_EXPERIMENTAL_TRANSFORM'): _english}


# ---- texts of apps (.pri): name of the entry -> text ----------------------------------------------------
_defender = 'SystemSettings/Resources/SettingsGroupWindowsDefender'
PRI = {
    'Microsoft.MicrosoftEdge_8wekyb3d8bbwe': {
        'Resources/Rating_Notification_RateIt_Button/[using:Windows.UI.Xaml.Automation]AutomationProperties/Name': ENGLISH,
        'Resources/Notification_Consent_Webcam_Text': '是否允许 %1 使用你的摄像头?'},                                              # 15063 says "microphone" here by mistake
    'Microsoft.Windows.CloudExperienceHost_cw5n1h2txyewy': {'oobeProvisioningEntry/ProvisioningSinglePackageLeadText': ENGLISH},
    'Windows.UI.SettingsAppThreshold': {
        **{f'SearchResources/{n}/{k}': ENGLISH for n in ('SettingsPageEnvironmentPrivacy', 'SettingsPageWindowsDefender', 'SystemSettings_Privacy_EnableCollectionOfUrlsAppsUse')
           for k in ('Description', 'HighKeywords')},
        _defender + 'RealTimeProtection/DisplayName': '实时保护', _defender + 'Exceptions/DisplayName': '排除',
        **{f'{_defender}{n}/DisplayName': ENGLISH for n in ('SideBySide', 'EnhancedNotifications', 'CloudProtection', 'WDO', 'SampleSubmission')},
        'SystemSettings/Resources/SystemSettings_PCSystem_WindowsActivationStatus/DisplayName': ENGLISH,
        'SystemSettings/Resources/SystemSettings_Flights_Dialogs_NoInternetHeader/Text': '连接到 Internet'},                    # 15063: "something went wrong"
    'Windows.UI.SettingsAdminFlowUIThreshold': {'resources/EnterProductKey_UpgradeButtonText': '升级'},                          # 15063: another button
    'Windows.UI.SettingsHandlers-nt': {'resources/SystemSettings_Privacy_EnableCollectionOfUrlsAppsUseDescription': ENGLISH}}

# ---- group policy texts ---------------------------------------------------------------------------------
ADML = {'WindowsUpdate.adml': {'string': ['AutoRestartNotificationStyleFull', 'AutoRestartNotificationStylePartial'], 'presentation whole': ['AutoRestartNotificationConfig_Title']}}
