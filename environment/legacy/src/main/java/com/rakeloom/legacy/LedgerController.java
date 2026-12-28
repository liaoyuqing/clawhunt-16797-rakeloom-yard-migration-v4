package com.rakeloom.legacy;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
public class LedgerController {
    private final JdbcTemplate jdbc;

    public LedgerController(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    @GetMapping("/health")
    public Map<String, Object> health() {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("status", "UP");
        body.put("system", "yard-monolith");
        Long posted = jdbc.queryForObject("SELECT COUNT(*) FROM legacy_ledger WHERE status = 'posted'", Long.class);
        body.put("legacy_rows", posted);
        return body;
    }

    @GetMapping("/legacy/ledger")
    public List<Map<String, Object>> ledger() {
        return jdbc.queryForList(
            "SELECT entry_key, entry_version, wagon_id, track_id, amount_mm, amount_kg, status FROM legacy_ledger ORDER BY entry_key");
    }
}
