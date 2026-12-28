package com.rakeloom.legacy;

import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;

/**
 * Reference implementation of the old monolith's hump planner. It is intentionally
 * naive: it ignores the no_hump flag, reasons in floating-point tons and never
 * reserves a hump second. The migrated services must not copy these behaviours.
 */
@RestController
public class HumpController {

    @SuppressWarnings("unchecked")
    @PostMapping("/legacy/hump/assign")
    public Map<String, Object> assign(@RequestBody Map<String, Object> request) {
        List<Map<String, Object>> wagons =
            (List<Map<String, Object>>) request.getOrDefault("wagons", Collections.emptyList());
        double capacityTons = ((Number) request.getOrDefault("track_weight_kg", 0)).doubleValue() / 1000.0;
        double usedTons = 0.0;
        List<Map<String, Object>> items = new ArrayList<>();
        for (Map<String, Object> wagon : wagons) {
            double weightTons = ((Number) wagon.getOrDefault("weight_kg", 0)).doubleValue() / 1000.0;
            usedTons += weightTons;
            Map<String, Object> item = new LinkedHashMap<>();
            item.put("wagon_id", wagon.get("id"));
            item.put("mode", "hump");
            item.put("track_id", request.getOrDefault("track_id", "T1"));
            item.put("weight_tons", weightTons);
            items.add(item);
        }
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("legacy", true);
        result.put("items", items);
        result.put("capacity_tons", capacityTons);
        result.put("used_tons", usedTons);
        result.put("capacity_ok", usedTons <= capacityTons);
        result.put("plan_second", request.get("plan_second"));
        return result;
    }
}
