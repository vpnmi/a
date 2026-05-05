#!/bin/bash
set -e
systemctl stop mysqld || /etc/init.d/mysqld stop || true
sleep 3
if pgrep -x mysqld >/dev/null 2>&1 || pgrep mariadbd >/dev/null 2>&1; then
  echo "MySQL still running, force kill"
  systemctl kill mysqld 2>/dev/null || true
  sleep 2
fi
mkdir -p /data/mysql
rsync -aX /www/server/data/ /data/mysql/
chown -R mysql:mysql /data/mysql
cp -a /etc/my.cnf /etc/my.cnf.bak.before_data_move
sed -i 's|^datadir = /www/server/data|datadir = /data/mysql|' /etc/my.cnf
sed -i 's|^innodb_data_home_dir = /www/server/data|innodb_data_home_dir = /data/mysql|' /etc/my.cnf
sed -i 's|^innodb_log_group_home_dir = /www/server/data|innodb_log_group_home_dir = /data/mysql|' /etc/my.cnf
sed -i 's|^slow-query-log-file=/www/server/data/|slow-query-log-file=/data/mysql/|' /etc/my.cnf
systemctl start mysqld || /etc/init.d/mysqld start
sleep 4
mysql -uroot -e "SELECT 1" && echo "MYSQL_OK"
mysql -uroot -e "SHOW VARIABLES LIKE 'datadir'; SHOW DATABASES;"
