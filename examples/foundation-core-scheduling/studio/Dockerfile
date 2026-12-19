FROM rivetline-base
COPY --from=rivetline-packages --chown=app:app /*.nupkg /studio-profile/packages/
COPY --from=rivetline-packages --chown=app:app /nuplane.lock.json /studio-profile/
COPY --from=rivetline-packages --chown=app:app /profile-desired.json /studio-profile/desired.json
COPY --chown=app:app appsettings.json appsettings.Development.json nuplane-management.json shells.json /app/
