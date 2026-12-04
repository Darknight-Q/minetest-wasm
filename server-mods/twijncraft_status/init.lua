local mod_name = core.get_current_modname()
local http = type(core.request_http_api) == "function" and core.request_http_api()
local url = core.settings:get("twijncraft_status_url")
local token = core.settings:get("twijncraft_status_token")

local function log_error(message)
	core.log("error", "[" .. mod_name .. "] " .. message)
end

if not http then
	log_error("HTTP access is unavailable. Check cURL support and secure.http_mods.")
	return
end

if not url or not url:match("^https://") then
	log_error("Set twijncraft_status_url to the HTTPS player-count endpoint.")
	return
end

if not token or #token < 32 then
	log_error("Set twijncraft_status_token to the server-only reporting token.")
	return
end

local warned = false
local reported = false
core.log("action", "[" .. mod_name .. "] Player-count reporting is configured.")

local function report_player_count()
	http.fetch({
		url = url,
		post_data = {
			players = tostring(#core.get_connected_players()),
		},
		timeout = 5,
		quiet = true,
		extra_headers = {
			"Authorization: Bearer " .. token,
		},
	}, function(result)
		local code = result and result.code
		local succeeded = result and result.succeeded and type(code) == "number"
			and code >= 200 and code < 300
		if not succeeded and not warned then
			warned = true
			local detail = result and result.data
			if type(detail) == "string" and detail ~= "" then
				detail = detail:gsub("[%c]", " "):sub(1, 180)
			else
				detail = "No response body; check HTTPS connectivity and cURL support."
			end
			log_error("Player-count report failed (HTTP " .. tostring(code) .. "): " .. detail)
		elseif succeeded then
			warned = false
			if not reported then
				reported = true
				core.log("action", "[" .. mod_name .. "] Player-count reporting is active.")
			end
		end
	end)

	core.after(15, report_player_count)
end

core.after(1, report_player_count)
