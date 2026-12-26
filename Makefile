.PHONY: up down reset eval load kill logs
up:      ## build and start the stack
	docker compose up -d --build --wait
down:
	docker compose down
reset:   ## wipe the database and start clean (the evaluation needs a clean database)
	docker compose down -v && docker compose up -d --build --wait
eval:    ## 49 cases + 3 known gaps; exit code 1 blocks a release
	docker compose run --rm tools -m evals.run_eval
load:    ## 50 simultaneous messages + racing approvers
	docker compose run --rm tools -m loadtest.run
kill:    ## SIGKILL mid-refund, restart, verify with the provider
	./scripts/kill_test.sh
logs:
	docker compose logs -f app
