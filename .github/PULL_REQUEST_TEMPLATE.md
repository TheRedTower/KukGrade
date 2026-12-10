## What and why

<!-- What does this change, and why? Link the issue if there is one. -->

## Checklist

- [ ] Tests added or updated (success, validation and permission cases where they apply)
- [ ] Backend: `ruff check`, `ruff format --check`, `pytest` pass
- [ ] Frontend: `lint`, `typecheck`, `test` pass
- [ ] API changes are declared in the backend and `backend/schema.yml` / `frontend/src/api/schema.ts` are regenerated
- [ ] Database changes include a migration
- [ ] Docs updated if behaviour or setup changed
- [ ] Reviewed against the [review checklist](https://github.com/TheRedTower/KukGrade/blob/dev/docs/development.md#review-checklist)
- [ ] A miss fixed here also adds the check that would have caught it, or says why only a person can ([why](https://github.com/TheRedTower/KukGrade/blob/dev/docs/development.md#every-miss-becomes-a-guard))
- [ ] No real student data, secrets or credentials anywhere in this change
