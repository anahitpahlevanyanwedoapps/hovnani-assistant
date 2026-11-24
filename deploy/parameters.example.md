# Production settings in SSM Parameter Store

On every deployment `deploy/deploy.sh` reads **every parameter under `/hovnani-assistant/prod/`** and writes them
to `/opt/hovnani-assistant/backend.env` (one `NAME='value'` per parameter, mode 600). The parameter name's last
part is the setting name. Meanings and allowed values: `backend/.env.production.example`.

Create them in the **deploy region** (the instance's region, `vars.AWS_REGION`), with your own admin credentials,
never from GitHub.

| Parameter | Type | Example / note |
|---|---|---|
| `/hovnani-assistant/prod/SECRET_KEY` | **SecureString** | `python3 -c "import secrets; print(secrets.token_urlsafe(48))"`; never the development key |
| `/hovnani-assistant/prod/ENVIRONMENT` | String | `production` |
| `/hovnani-assistant/prod/COOKIE_SECURE` | String | `false` while plain HTTP; `true` after the HTTPS step |
| `/hovnani-assistant/prod/DATABASE_URL` | String | `sqlite+aiosqlite:///./data/assistant.db` |
| `/hovnani-assistant/prod/AWS_REGION` | String | Bedrock region, e.g. `us-east-1` |
| `/hovnani-assistant/prod/LLM_PROVIDER` | String | `bedrock` |
| `/hovnani-assistant/prod/BEDROCK_MODEL_ID` | String | inference profile or model id |
| `/hovnani-assistant/prod/EMERGENCY_PROVIDER` | String | `llm` |
| `/hovnani-assistant/prod/EMERGENCY_MODEL_ID` | String | optional: **leave out** to use `BEDROCK_MODEL_ID` |
| `/hovnani-assistant/prod/GUARDRAIL_TIMEOUT_SECONDS` | String | `5` |
| `/hovnani-assistant/prod/GUARDRAIL_PROVIDER` | String | `bedrock` |
| `/hovnani-assistant/prod/BEDROCK_GUARDRAIL_ID` | String | guardrail id |
| `/hovnani-assistant/prod/BEDROCK_GUARDRAIL_VERSION` | String | published version, e.g. `1` |
| `/hovnani-assistant/prod/ROUTER_PROVIDER` | String | `llm` |
| `/hovnani-assistant/prod/ROUTER_MODEL_ID` | String | optional: **leave out** to use `BEDROCK_MODEL_ID` |
| `/hovnani-assistant/prod/ROUTER_MIN_CONFIDENCE` | String | `0.4` |
| `/hovnani-assistant/prod/KNOWLEDGE_PROVIDER` | String | `bedrock` |
| `/hovnani-assistant/prod/BEDROCK_KB_ID` | String | Knowledge Base id |
| `/hovnani-assistant/prod/RETRIEVE_TOP_K` | String | `5` |
| `/hovnani-assistant/prod/RETRIEVE_MIN_SCORE` | String | `0.3` |
| `/hovnani-assistant/prod/RETRIEVE_MAX_QUERY_CHARS` | String | `1000` |
| `/hovnani-assistant/prod/ALLOW_GENERAL_ANSWERS` | String | `false` |

Rules (`deploy.sh` stops the deployment otherwise):
- `SECRET_KEY` and `ENVIRONMENT` must exist.
- Values can't contain a newline or a single quote `'`. Parameter Store doesn't allow empty values: leave
  optional settings out instead.
- **Never** add `AWS_PROFILE`, `AWS_ACCESS_KEY_ID` or `AWS_SECRET_ACCESS_KEY`: the app uses the instance role.
- Only SecureString values are encrypted. The ids above aren't secret; make one SecureString if you prefer, the
  instance role can decrypt (default `aws/ssm` key).

## Create them with the AWS CLI

```bash
R=us-east-1                      # the deploy region
P=/hovnani-assistant/prod

aws ssm put-parameter --region $R --name $P/SECRET_KEY --type SecureString --overwrite \
  --value "$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"

put() { aws ssm put-parameter --region $R --name "$P/$1" --type String --overwrite --value "$2" >/dev/null && echo "$1"; }
put ENVIRONMENT production
put COOKIE_SECURE false
put DATABASE_URL 'sqlite+aiosqlite:///./data/assistant.db'
put AWS_REGION us-east-1
put LLM_PROVIDER bedrock
put BEDROCK_MODEL_ID '<inference-profile-or-model-id>'
put EMERGENCY_PROVIDER llm
put GUARDRAIL_TIMEOUT_SECONDS 5
put GUARDRAIL_PROVIDER bedrock
put BEDROCK_GUARDRAIL_ID '<guardrail-id>'
put BEDROCK_GUARDRAIL_VERSION 1
put ROUTER_PROVIDER llm
put ROUTER_MIN_CONFIDENCE 0.4
put KNOWLEDGE_PROVIDER bedrock
put BEDROCK_KB_ID '<knowledge-base-id>'
put RETRIEVE_TOP_K 5
put RETRIEVE_MIN_SCORE 0.3
put RETRIEVE_MAX_QUERY_CHARS 1000
put ALLOW_GENERAL_ANSWERS false
```

Check (names and types only, no values):

```bash
aws ssm get-parameters-by-path --region $R --path $P --recursive \
  --query 'Parameters[].[Name,Type]' --output table
```

Change one later: `put COOKIE_SECURE true` (same command), then run the **Deploy** workflow with the current tag.
Remove one: `aws ssm delete-parameter --region $R --name $P/ROUTER_MODEL_ID`, then redeploy.
