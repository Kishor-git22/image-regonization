# Starts Valkey with its users in a file in memory. The same rules as infra/docker-compose.yml, and
# infra/tests/test_helm_chart.sh checks that they stay the same.
for password in "$VALKEY_PASSWORD" "$VALKEY_API_PASSWORD"; do
  # Each word of an ACL line is a rule, so a password like "x nopass" would turn the password off.
  case "$password" in
    (*[!A-Za-z0-9]* | "") echo "both Valkey passwords must be letters and digits only" >&2; exit 1 ;;
  esac
  [ "${#password}" -ge 32 ] || { echo "both Valkey passwords must be at least 32 characters" >&2; exit 1; }
done
umask 077
{
  printf 'user default on >%s ~* &* +@all\n' "$VALKEY_PASSWORD"
  printf 'user artlens_api on >%s resetchannels ~rate:* ~phash:* -@all +ping +incr +incrby +expire +smembers +sadd +srem +hget +hmget +hset +hdel +multi +exec +discard +client|setinfo\n' "$VALKEY_API_PASSWORD"
} > /tmp/users.acl
exec valkey-server --aclfile /tmp/users.acl --appendonly yes --dir /storage
