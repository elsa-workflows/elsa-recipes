FROM rivetline-base
LABEL org.opencontainers.image.title="Elsa Core profile server"
LABEL org.opencontainers.image.source="https://github.com/elsa-workflows/elsa-recipes"
ENV ConnectionStrings__Elsa="Data Source=/app/data/elsa.db"
ENV Elsa__Authentication__Enabled=true Elsa__Identity__OpenIddict__EntityFrameworkCore__Enabled=true
COPY shells.json /app/shells.json
COPY empty-shell-overlay.json /app/shells.Production.json
COPY empty-shell-overlay.json /app/shells.Development.json
