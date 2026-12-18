# SIRE — Retención de propuestas SUNAT en R2

Las conciliaciones y los pedidos "solo propuesta" guardan el TXT de la propuesta
de SUNAT en el storage (R2 en producción) bajo el prefijo:

```
sire/propuestas/{company_id}/{job_id}/propuesta-{periodo}.txt
```

Esto permite que el usuario la descargue luego (TXT original o Excel on-demand,
ver [`routes.py`](../../src/modules/sire/api/routes.py) → `GET /api/sire/jobs/{id}/propuesta`).

Las propuestas pueden ser muy grandes (clientes con millones de comprobantes al
mes), así que **no se guardan indefinidamente**: la retención la gobierna una
**regla de ciclo de vida (lifecycle) de R2** sobre ese prefijo. La aplicación no
borra por sí misma; delega la purga a R2.

> No hay nada sensible aquí: solo el prefijo y los días de retención. Los secretos
> (`S3_ACCESS_KEY`, `S3_SECRET_KEY`) viven solo en variables de entorno de Railway,
> nunca en el repo.

## Configurar la regla (retención: 90 días)

**Bucket:** el de la variable `S3_BUCKET` (ver [`env-vars.md`](./env-vars.md); por
defecto `plataforma`).

### Opción A — Panel de Cloudflare (recomendado)

1. Cloudflare Dashboard → **R2** → abre el bucket de `S3_BUCKET`.
2. Pestaña **Settings** → sección **Object lifecycle rules** → **Add rule**.
3. Configura:
   - **Rule name:** `sire-propuestas-90d`
   - **Prefix:** `sire/propuestas/`
   - **Action:** *Delete objects* (expirar) a los **90 días** desde su creación.
4. Guarda. La regla corre sola; no requiere despliegue.

### Opción B — AWS CLI / API S3 (equivalente)

R2 es compatible con la API S3. Con credenciales de R2 y el endpoint
(`S3_ENDPOINT_URL`), aplica este `lifecycle.json`:

```json
{
  "Rules": [
    {
      "ID": "sire-propuestas-90d",
      "Status": "Enabled",
      "Filter": { "Prefix": "sire/propuestas/" },
      "Expiration": { "Days": 90 }
    }
  ]
}
```

```bash
aws s3api put-bucket-lifecycle-configuration \
  --endpoint-url "$S3_ENDPOINT_URL" \
  --bucket "$S3_BUCKET" \
  --lifecycle-configuration file://lifecycle.json
```

## Notas

- La retención solo afecta a objetos bajo `sire/propuestas/`. Reportes y CSVs de
  conciliación (otros prefijos) no se tocan.
- Cambiar la ventana (p. ej. a 30 o 180 días) es solo editar el valor de la regla;
  no requiere cambios de código.
- Jobs antiguos (anteriores a esta función) no tienen propuesta guardada: su
  columna `sunat_propuesta_path` queda en `NULL` y no muestran botón de descarga.
