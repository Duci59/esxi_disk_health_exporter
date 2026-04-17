import paramiko, re, time, yaml, logging, os, ssl
from prometheus_client import (
    start_http_server, Gauge, REGISTRY,
    PROCESS_COLLECTOR, PLATFORM_COLLECTOR
)
from pyVmomi import vim
from pyVim.connect import SmartConnect, Disconnect

logging.basicConfig(level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S')
log = logging.getLogger(__name__)

REGISTRY.unregister(PROCESS_COLLECTOR)
REGISTRY.unregister(PLATFORM_COLLECTOR)
try:
    from prometheus_client import GC_COLLECTOR
    REGISTRY.unregister(GC_COLLECTOR)
except ImportError: pass

LBL_NVME = ['host_ip', 'adapter']
LBL_SATA = ['host_ip', 'device', 'model', 'vendor']
LBL_HOST = ['host_ip']

nvme_spare              = Gauge('esxi_nvme_available_spare_pct',
    'NVMe available spare blocks (%)', LBL_NVME)
nvme_spare_threshold    = Gauge('esxi_nvme_available_spare_threshold_pct',
    'NVMe spare threshold (%)', LBL_NVME)
nvme_used_pct           = Gauge('esxi_nvme_percentage_used',
    'NVMe % TBW lifetime used', LBL_NVME)
nvme_temp_c             = Gauge('esxi_nvme_composite_temperature_celsius',
    'NVMe composite temperature (C)', LBL_NVME)
nvme_sensor1_c          = Gauge('esxi_nvme_sensor1_temperature_celsius',
    'NVMe sensor 1 controller (C)', LBL_NVME)
nvme_sensor2_c          = Gauge('esxi_nvme_sensor2_temperature_celsius',
    'NVMe sensor 2 NAND (C)', LBL_NVME)
nvme_tbw                = Gauge('esxi_nvme_tbw_written_tb',
    'NVMe total bytes written (TB)', LBL_NVME)
nvme_tbr                = Gauge('esxi_nvme_tbr_read_tb',
    'NVMe total bytes read (TB)', LBL_NVME)
nvme_media_errors       = Gauge('esxi_nvme_media_errors_total',
    'NVMe media errors', LBL_NVME)
nvme_error_log          = Gauge('esxi_nvme_error_log_entries_total',
    'NVMe error log entries', LBL_NVME)
nvme_power_hours        = Gauge('esxi_nvme_power_on_hours_total',
    'NVMe power-on hours', LBL_NVME)
nvme_power_cycles       = Gauge('esxi_nvme_power_cycles_total',
    'NVMe power cycles', LBL_NVME)
nvme_unsafe_shutdowns   = Gauge('esxi_nvme_unsafe_shutdowns_total',
    'NVMe unsafe shutdowns', LBL_NVME)
nvme_spare_below_thr    = Gauge('esxi_nvme_spare_below_threshold',
    'NVMe spare below threshold (1=true)', LBL_NVME)
nvme_temp_warning       = Gauge('esxi_nvme_temperature_warning',
    'NVMe temp warning flag (1=true)', LBL_NVME)
nvme_reliability_deg    = Gauge('esxi_nvme_reliability_degraded',
    'NVMe reliability degraded (1=true)', LBL_NVME)
nvme_read_only          = Gauge('esxi_nvme_read_only_mode',
    'NVMe read-only mode (1=critical)', LBL_NVME)
nvme_backup_fail        = Gauge('esxi_nvme_volatile_backup_device_failure',
    'NVMe backup capacitor failure (1=true)', LBL_NVME)
sata_health             = Gauge('esxi_sata_health_status',
    'SATA health (1=OK, 0=WARN)', LBL_SATA)
sata_temp_c             = Gauge('esxi_sata_temperature_celsius',
    'SATA temperature (C)', LBL_SATA)
sata_reallocated        = Gauge('esxi_sata_reallocated_sectors_total',
    'SATA reallocated sectors', LBL_SATA)
sata_power_hours        = Gauge('esxi_sata_power_on_hours_total',
    'SATA power-on hours', LBL_SATA)
sata_power_cycles       = Gauge('esxi_sata_power_cycles_total',
    'SATA power cycles', LBL_SATA)
collect_success         = Gauge('esxi_disk_collect_success',
    'Collection success (1=ok, 0=fail)', LBL_HOST)
collect_duration        = Gauge('esxi_disk_collect_duration_seconds',
    'Collection duration', LBL_HOST)
ssh_auto_managed        = Gauge('esxi_disk_ssh_auto_managed',
    'SSH auto-enabled this cycle (1=yes)', LBL_HOST)

def ssh_run(client, cmd):
    _, stdout, _ = client.exec_command(cmd, timeout=30)
    return stdout.read().decode(errors='replace')

def to_int(v):
    if not v or v == 'N/A': return 0
    try: return int(str(v),16) if str(v).startswith('0x') else int(v)
    except: return 0

def get_val(pattern, text):
    m = re.search(pattern, text, re.IGNORECASE)
    return m.group(1).strip() if m else 'N/A'

def bool_flag(v):
    return 1 if str(v).lower() == 'true' else 0

def vsphere_connect(cfg):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode    = ssl.CERT_NONE
    return SmartConnect(host=cfg['host'],
        user=cfg['username'], pwd=cfg['password'], sslContext=ctx)

def get_ssh_service(si):
    content    = si.RetrieveContent()
    container = content.viewManager.CreateContainerView(
        content.rootFolder, [vim.HostSystem], True
    )
    host_list = container.view
    if not host_list:
        container.Destroy()
        return None, None

    host_obj = host_list[0]
    container.Destroy()

    svc_system = host_obj.configManager.serviceSystem
    for svc in svc_system.serviceInfo.service:
        if svc.key == 'TSM-SSH':
            return svc_system, svc
    return None, None

def is_ssh_running(si):
    _, svc = get_ssh_service(si)
    return svc.running if svc else False

def enable_ssh(si, host):
    try:
        svc_system, svc = get_ssh_service(si)
        if svc is None:
            log.error(f'[{host}] TSM-SSH not found')
            return False
        if svc.running:
            log.info(f'[{host}] SSH already running')
            return True
        svc_system.StartService(id='TSM-SSH')
        for i in range(15):
            time.sleep(1)
            _, s = get_ssh_service(si)
            if s and s.running:
                log.info(f'[{host}] SSH enabled ({i+1}s)')
                return True
        log.warning(f'[{host}] SSH enable timeout')
        return False
    except Exception as e:
        log.error(f'[{host}] enable_ssh error: {e}')
        return False

def disable_ssh(si, host):
    try:
        svc_system, svc = get_ssh_service(si)
        if svc and svc.running:
            svc_system.StopService(id='TSM-SSH')
            log.info(f'[{host}] SSH disabled')
    except Exception as e:
        log.error(f'[{host}] disable_ssh error: {e}')

def ssh_connect(cfg):
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(hostname=cfg['host'],
        username=cfg['username'], password=cfg['password'],
        timeout=15, look_for_keys=False, allow_agent=False)
    return client

def collect_nvme(client, host):
    out      = ssh_run(client,'esxcli nvme device list 2>/dev/null')
    adapters = re.findall(r'^(vmhba\d+)', out, re.MULTILINE)
    for adapter in adapters:
        smart = ssh_run(client,
            f'esxcli nvme device log smart get -A {adapter} 2>/dev/null')
        if not smart.strip(): continue
        lb = dict(host_ip=host, adapter=adapter)
        spare   = get_val(r'Available Spare:\s+(\d+)', smart)
        sp_th   = get_val(r'Available Spare Threshold:\s+(\d+)', smart)
        used    = get_val(r'Percentage Used:\s+(\d+)', smart)
        temp_k  = get_val(r'Composite Temperature:\s+(\d+)', smart)
        s1_k    = get_val(r'Temperature Sensor 1:\s+(\d+)', smart)
        s2_k    = get_val(r'Temperature Sensor 2:\s+(\d+)', smart)
        merr    = get_val(r'Media Errors:\s+(0x[\da-f]+|\d+)', smart)
        dwrite  = get_val(r'Data Units Written:\s+(0x[\da-f]+|\d+)', smart)
        dread   = get_val(r'Data Units Read:\s+(0x[\da-f]+|\d+)', smart)
        phours  = get_val(r'Power On Hours:\s+(0x[\da-f]+|\d+)', smart)
        pcycles = get_val(r'Power Cycles:\s+(0x[\da-f]+|\d+)', smart)
        unsafe  = get_val(r'Unsafe Shutdowns:\s+(0x[\da-f]+|\d+)', smart)
        errlog  = get_val(r'Number of Error Info Log Entries:\s+(0x[\da-f]+|\d+)', smart)
        sp_warn = get_val(r'Available Spare Space Below Threshold:\s+(\w+)', smart)
        t_warn  = get_val(r'Temperature Warning:\s+(\w+)', smart)
        reliab  = get_val(r'NVM Subsystem Reliability Degradation:\s+(\w+)', smart)
        rdonly  = get_val(r'Read Only Mode:\s+(\w+)', smart)
        vol_bak = get_val(r'Volatile Memory Backup Device Failure:\s+(\w+)', smart)
        temp_c = to_int(temp_k)-273 if temp_k!='N/A' else 0
        s1_c   = to_int(s1_k)-273 if s1_k!='N/A' and to_int(s1_k)>0 else 0
        s2_c   = to_int(s2_k)-273 if s2_k!='N/A' and to_int(s2_k)>0 else 0
        tbw    = to_int(dwrite)*512000/1e12
        tbr    = to_int(dread)*512000/1e12
        nvme_spare.labels(**lb).set(to_int(spare) if spare!='N/A' else 0)
        nvme_spare_threshold.labels(**lb).set(to_int(sp_th) if sp_th!='N/A' else 0)
        nvme_used_pct.labels(**lb).set(to_int(used) if used!='N/A' else 0)
        nvme_temp_c.labels(**lb).set(temp_c)
        nvme_sensor1_c.labels(**lb).set(s1_c)
        nvme_sensor2_c.labels(**lb).set(s2_c)
        nvme_tbw.labels(**lb).set(round(tbw,3))
        nvme_tbr.labels(**lb).set(round(tbr,3))
        nvme_media_errors.labels(**lb).set(to_int(merr))
        nvme_error_log.labels(**lb).set(to_int(errlog))
        nvme_power_hours.labels(**lb).set(to_int(phours))
        nvme_power_cycles.labels(**lb).set(to_int(pcycles))
        nvme_unsafe_shutdowns.labels(**lb).set(to_int(unsafe))
        nvme_spare_below_thr.labels(**lb).set(bool_flag(sp_warn))
        nvme_temp_warning.labels(**lb).set(bool_flag(t_warn))
        nvme_reliability_deg.labels(**lb).set(bool_flag(reliab))
        nvme_read_only.labels(**lb).set(bool_flag(rdonly))
        nvme_backup_fail.labels(**lb).set(bool_flag(vol_bak))
        log.info(f'[{host}] {adapter}: spare={spare}% used={used}% temp={temp_c}C tbw={tbw:.2f}TB merr={to_int(merr)}')

def collect_sata(client, host):
    out = ssh_run(client,
        "esxcli storage core device list | grep -E '^t10|^naa|^eui' | head -30")
    for dev in [d.strip() for d in out.splitlines() if d.strip()]:
        dev_info = ssh_run(client,
            f"esxcli storage core device list 2>/dev/null"
            f" | grep -A 25 '^{re.escape(dev)}'")
        model  = get_val(r'Model:\s+(.+)', dev_info)
        vendor = get_val(r'Vendor:\s+(.+)', dev_info)
        if 'RAID' in dev_info.upper() or 'PERC' in dev_info.upper():
            log.info(f'[{host}] Skipping RAID: {dev[:30]}')
            continue
        smart   = ssh_run(client,
            f'esxcli storage core device smart get -d {dev} 2>/dev/null')
        health  = get_val(r'Health Status\s+(\w+)', smart)
        temp    = get_val(r'Drive Temperature\s+(\d+)', smart)
        realloc = get_val(r'Reallocated Sector Count\s+(\d+)', smart)
        phours  = get_val(r'Power-on Hours\s+(\d+)', smart)
        pcycles = get_val(r'Power Cycle Count\s+(\d+)', smart)
        if health == 'N/A' and temp == 'N/A': continue
        short = dev[-40:] if len(dev)>40 else dev
        lb = dict(host_ip=host, device=short,
            model=model[:30] if model!='N/A' else 'unknown',
            vendor=vendor[:20] if vendor!='N/A' else 'unknown')
        sata_health.labels(**lb).set(
            1 if health.upper() in ('OK','GOOD') else 0)
        if temp!='N/A':    sata_temp_c.labels(**lb).set(float(temp))
        if realloc!='N/A': sata_reallocated.labels(**lb).set(float(realloc))
        if phours!='N/A':  sata_power_hours.labels(**lb).set(float(phours))
        if pcycles!='N/A': sata_power_cycles.labels(**lb).set(float(pcycles))

def collect_host(cfg):
    host = cfg['host']
    t0   = time.time()
    si   = None
    ssh_was_off = False
    try:
        log.info(f'[{host}] Connecting via vSphere API...')
        si = vsphere_connect(cfg)
    except Exception as e:
        log.error(f'[{host}] vSphere API failed: {e}')
        collect_success.labels(host_ip=host).set(0)
        return
    try:
        ssh_running = is_ssh_running(si)
        if not ssh_running:
            ok = enable_ssh(si, host)
            if not ok:
                collect_success.labels(host_ip=host).set(0)
                ssh_auto_managed.labels(host_ip=host).set(0)
                return
            ssh_was_off = True
            ssh_auto_managed.labels(host_ip=host).set(1)
        else:
            ssh_auto_managed.labels(host=host).set(0)
        time.sleep(2)
        ssh_client = None
        try:
            ssh_client = ssh_connect(cfg)
            collect_nvme(ssh_client, host)
            collect_sata(ssh_client, host)
            elapsed = round(time.time()-t0, 2)
            collect_success.labels(host_ip=host).set(1)
            collect_duration.labels(host_ip=host).set(elapsed)
            log.info(f'[{host}] Done in {elapsed}s')
        except Exception as e:
            log.error(f'[{host}] collect error: {e}')
            collect_success.labels(host_ip=host).set(0)
        finally:
            if ssh_client:
                try: ssh_client.close()
                except: pass
    finally:
        if ssh_was_off:
            disable_ssh(si, host)
        if si:
            try: Disconnect(si)
            except: pass

def load_config(path):
    with open(path) as f: return yaml.safe_load(f)

if __name__ == '__main__':
    cfg_path = os.environ.get('CONFIG_PATH',
        'esxi_disk_health_config.yml')
    cfg      = load_config(cfg_path)
    port     = cfg.get('exporter_port',    9700)
    interval = cfg.get('collect_interval', 300)
    hosts    = cfg.get('esxi_hosts',       [])
    if not hosts:
        log.error('No esxi_hosts defined'); exit(1)
    log.info(f'Starting esxi-disk-health-exporter on :{port}')
    log.info(f'Monitoring {len(hosts)} ESXi host(s)')
    start_http_server(port)
    while True:
        for hcfg in hosts: collect_host(hcfg)
        time.sleep(interval)
