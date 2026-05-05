import paramiko
host='81.68.81.201'; user='ubuntu'; password='kuibenhui@070809'
client=paramiko.SSHClient(); client.set_missing_host_key_policy(paramiko.AutoAddPolicy()); client.connect(hostname=host,username=user,password=password,port=22,timeout=15)

def run(cmd,sudo=False):
    real = ("sudo -S -p '' " + cmd) if sudo else cmd
    stdin, stdout, stderr = client.exec_command(real, get_pty=True)
    if sudo:
        stdin.write(password+'\n'); stdin.flush()
    out=stdout.read().decode('utf-8','replace'); err=stderr.read().decode('utf-8','replace'); code=stdout.channel.recv_exit_status()
    print('$',real)
    if out.strip(): print(out.strip())
    if err.strip(): print('ERR:',err.strip())
    print('EXIT=',code,'\n')

run('systemctl --no-pager --full status wb-web.service', sudo=True)
run('journalctl -u wb-web.service -n 80 --no-pager', sudo=True)
run("bash -lc 'python3 /www/wwwroot/wb/wbweb/api_server.py'", sudo=False)
client.close()
