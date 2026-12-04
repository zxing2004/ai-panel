#!/usr/bin/env bash
# AI 面板特权操作白名单包装器
#
# 目的：面板以普通用户运行，仅通过本脚本执行受限的特权操作，
#      避免在 sudoers 中放行任意命令。
#
# 部署：
#   sudo install -m 755 privileged.sh /usr/local/sbin/aipanel-privileged
#   sudo /usr/sbin/visudo -f /etc/sudoers.d/ai-panel  （内容见下）
#
# /etc/sudoers.d/ai-panel 参考：
#   aipanel ALL=(root) NOPASSWD: /usr/local/sbin/aipanel-privileged
#
# 用法：aipanel-privileged <verb> [args...]
set -euo pipefail

VERB="${1:-}"
shift || true

case "$VERB" in
  systemctl)
    # 仅允许对 aipanel- 前缀的单元和 docker 操作
    SUB="${1:-}"; UNIT="${2:-}"
    case "$SUB" in
      start|stop|restart|enable|disable|is-active|daemon-reload)
        if [ "$SUB" = "daemon-reload" ]; then
          exec /usr/bin/systemctl daemon-reload
        fi
        case "$UNIT" in
          aipanel-*|docker|docker.service) exec /usr/bin/systemctl "$SUB" "$UNIT" ;;
          *) echo "拒绝：不允许操作单元 $UNIT" >&2; exit 1 ;;
        esac
        ;;
      *) echo "拒绝：不支持的 systemctl 动作 $SUB" >&2; exit 1 ;;
    esac
    ;;

  write-unit)
    # 从 stdin 写入单元文件，文件名限定前缀；写入后统一权限为 644
    NAME="${1:-}"
    case "$NAME" in
      aipanel-*.service)
        /usr/bin/tee "/etc/systemd/system/$NAME" > /dev/null
        /usr/bin/chmod 644 "/etc/systemd/system/$NAME"
        echo "written: /etc/systemd/system/$NAME"
        ;;
      *) echo "拒绝：单元名必须以 aipanel- 开头" >&2; exit 1 ;;
    esac
    ;;

  remove-unit)
    NAME="${1:-}"
    case "$NAME" in
      aipanel-*.service)
        /usr/bin/rm -f "/etc/systemd/system/$NAME"
        /usr/bin/systemctl daemon-reload
        echo "removed: /etc/systemd/system/$NAME"
        ;;
      *) echo "拒绝：仅允许移除 aipanel- 前缀的单元" >&2; exit 1 ;;
    esac
    ;;

  apt-install)
    PKGS="$*"
    for p in $PKGS; do
      case "$p" in
        docker.io|docker-compose-v2) ;;
        *) echo "拒绝：不允许安装 $p" >&2; exit 1 ;;
      esac
    done
    exec /usr/bin/env DEBIAN_FRONTEND=noninteractive /usr/bin/apt-get install -y -qq $PKGS
    ;;

  write-daemon-json)
    exec /usr/bin/tee /etc/docker/daemon.json
    ;;

  mkdir-etc-docker)
    exec /usr/bin/mkdir -p /etc/docker
    ;;

  *)
    echo "拒绝：未知动作 '$VERB'" >&2
    echo "可用：systemctl | write-unit | apt-install | write-daemon-json | mkdir-etc-docker" >&2
    exit 1
    ;;
esac
