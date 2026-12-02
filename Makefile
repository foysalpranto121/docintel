.PHONY: up down test test-pg eval dataset dev-api dev-worker dev-web

up:            ## start the whole stack with Docker
	docker compose up --build -d

down:
	docker compose down

test:          ## backend tests on SQLite + frontend unit tests
	cd backend && python -m pytest -q
	cd frontend && npm test

test-pg:       ## backend tests against PostgreSQL + pgvector (TEST_DATABASE_URL must be set)
	cd backend && python -m pytest -q

dataset:       ## generate the labeled evaluation dataset (incl. 1,000-page PDF)
	cd backend && python -m evaluation.generate_dataset --out evaluation/dataset --seed 42 --large

eval: dataset  ## run the evaluation (set ANTHROPIC_API_KEY and EXTRACTOR=hybrid for the LLM path)
	cd backend && python -m evaluation.run_evaluation --dataset evaluation/dataset --extractor $${EXTRACTOR:-rules}

dev-api:
	cd backend && uvicorn app.main:app --reload --port 8000

dev-worker:
	cd backend && celery -A app.worker.celery_app worker -Q documents -c 2 -l INFO

dev-web:
	cd frontend && npm run dev
