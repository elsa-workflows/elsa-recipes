FROM rivetline-base
ENV ConnectionStrings__Elsa="Data Source=/app/data/elsa.db"
ENV Elsa__Authentication__Enabled=true Elsa__Identity__OpenIddict__EntityFrameworkCore__Enabled=true
COPY --from=rivetline-packages --chown=app:app /*.nupkg /app/profile-packages/
COPY --from=rivetline-packages --chown=app:app /nuplane.lock.json /profile-desired.json /app/
COPY --chown=app:app appsettings.json shells.json /app/
COPY --chown=app:app profile-activities/ /app/profile-activities/
