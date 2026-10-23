FROM node:20-alpine AS builder

WORKDIR /app
COPY dashboard/package.json dashboard/package-lock.json* ./
RUN npm install || true
COPY dashboard/ ./
RUN npm run build

FROM nginx:1.27-alpine
COPY --from=builder /app/dist /usr/share/nginx/html

# The nginx config is a TEMPLATE.
#
# dashboard/nginx.conf carries exactly one placeholder --
# @@AGENT_CORP_API_KEY@@ -- and the entrypoint fills it in with the key
# read out of the ONE secrets file before nginx starts. The template
# lives OUTSIDE /etc/nginx/templates/ on purpose: the stock nginx image
# renders that directory with a blanket envsubst, which would eat
# nginx's own variables ($host, $remote_addr, $control_plane, ...).
COPY dashboard/nginx.conf /etc/nginx/nginx.conf.template

# The entrypoint renders that template and then runs nginx.
#
# It is POSIX sh -- busybox has sh, sed, grep and tr, so the image needs
# nothing else -- and the CR is stripped on the way in, because a
# checkout on Windows gives the file CRLF endings and a shell script
# with CRLF endings does not run.
COPY dashboard/entrypoint.sh /tmp/entrypoint.sh
RUN tr -d '\r' < /tmp/entrypoint.sh > /usr/local/bin/agent-corp-entrypoint.sh \
    && chmod +x /usr/local/bin/agent-corp-entrypoint.sh \
    && rm -f /tmp/entrypoint.sh

EXPOSE 80

ENTRYPOINT ["/usr/local/bin/agent-corp-entrypoint.sh"]
CMD ["nginx", "-g", "daemon off;"]
