sh -c '
LOG=/data/companies/companies/cd08aa95e7e7/container.log
T=f409f69e
echo "--- everything about this job ---"
grep -a "$T" "$LOG" | tail -30 | cut -c1-230
'
