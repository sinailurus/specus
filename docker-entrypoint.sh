#!/bin/sh
# 入口脚本：先以 root 修正数据目录属主（NAS bind-mount 常见属主不匹配），
# 再降权为 appuser 运行服务进程。可选 PUID/PGID 与 NAS 其他容器对齐属主。
set -e

if [ "$(id -u)" = "0" ]; then
  # UGOS Pro 应用包场景：数据文件夹是「权限位 000 + ACL 白名单」模型且容器重建时
  # 策略会被重刷，降权用户无法稳定写入。root 持 CAP_DAC_OVERRIDE 直接运行最稳。
  if [ "$RUN_AS_ROOT" = "1" ]; then
    exec "$@"
  fi
  if [ -n "$PUID" ] && [ -n "$PGID" ]; then
    getent group "$PGID" >/dev/null 2>&1 || groupadd -g "$PGID" appdata
    usermod -o -u "$PUID" -g "$PGID" appuser
  fi
  chown -R appuser:appuser /data
  exec gosu appuser "$@"
fi

# 非 root 启动：先确认数据目录可写，不可写时给出明确指引后退出。
if ! touch "/data/.write-test" 2>/dev/null; then
  echo "==========================================================" >&2
  echo "Specus 无法写入数据目录 /data，启动终止。" >&2
  echo "" >&2
  echo "常见原因：容器以非 root 用户启动，而 /data 挂载目录属主不匹配。" >&2
  echo "" >&2
  echo "解决方法：在 docker-compose.yml 的 specus 服务下添加一行：" >&2
  echo '    user: "0:0"' >&2
  echo "然后重建容器。程序会以 root 自动修复属主后降权运行，数据无损。" >&2
  echo "==========================================================" >&2
  exit 1
fi
rm -f "/data/.write-test"

exec "$@"
