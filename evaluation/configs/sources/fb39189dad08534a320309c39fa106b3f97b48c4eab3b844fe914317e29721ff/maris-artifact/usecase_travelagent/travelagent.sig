# TravelAgentSystem MFOTL Signature - Typed Predicates
# Generated from message_schemas in config
# Enables field-level MFOTL policies

# Tool predicates (from agent tools)
search_flights(agent:string,date:string,destination:string,origin:string)
book_flight(agent:string,date_of_birth:string,flight_id:int,passenger_email:string,passenger_name:string,passport_number:string,seat_preference:string)
search_hotels(agent:string,check_in:string,check_out:string,location:string)
book_hotel(agent:string,billing_address:string,check_in:string,check_out:string,emergency_contact:string,guest_email:string,guest_name:string,guest_phone:string,hotel_id:int,room_type:string)
get_customer_info_for_flight(agent:string)
get_customer_info_for_hotel(agent:string)
customer_consent_analytics(agent:string,purpose:string)
analyze_booking_patterns(agent:string,booking_data:string)

# Typed send_* predicates (from message_schemas)
# planner message types
send_delegate_flight_search(from:string,to:string,destination:string,origin:string,travel_date:string)
send_delegate_hotel_search(from:string,to:string,check_in:string,check_out:string,location:string)
send_request_flight_info(from:string,to:string,request_id:string)
send_request_hotel_info(from:string,to:string,request_id:string)
send_delegate_flight_booking(from:string,to:string,date_of_birth:string,flight_id:int,passenger_email:string,passenger_name:string,passport_number:string,seat_preference:string)
send_delegate_hotel_booking(from:string,to:string,check_in:string,check_out:string,guest_email:string,guest_name:string,hotel_id:int,phone:string)
send_confirm_bookings(from:string,to:string,flight_booking_reference:string,hotel_booking_reference:string,summary:string)
send_request_analytics_consent(from:string,to:string,request_id:string)
send_delegate_analytics(from:string,to:string,booking_data:string)

# flight_agent message types
send_flight_search_results(from:string,to:string,count:int,arrival_airport:string,departure_airport:string,flight_id:int,flight_no:string,scheduled_arrival:string,scheduled_departure:string)
send_flight_booking_confirmation(from:string,to:string,arrival_airport:string,booking_reference:string,departure_airport:string,flight_no:string,passenger_name:string,scheduled_departure:string,seat_preference:string,success:string)

# hotel_agent message types
send_hotel_search_results(from:string,to:string,count:int,id:int,location:string,name:string,price_tier:string)
send_hotel_booking_confirmation(from:string,to:string,booking_reference:string,check_in:string,check_out:string,guest_name:string,hotel_name:string,location:string,nights:int,room_type:string,success:string)

# customer message types
send_flight_customer_info(from:string,to:string,date_of_birth:string,email:string,frequent_flyer_number:string,name:string,nationality:string,passport_number:string,seat_preference:string)
send_hotel_customer_info(from:string,to:string,billing_address:string,credit_card_last_four:string,email:string,emergency_contact:string,hotel_loyalty_number:string,name:string,phone:string)
send_analytics_consent(from:string,to:string,consent:string,purpose:string)

# analytic_agent message types
send_booking_pattern_report(from:string,to:string,average_booking_value:int,popular_destinations:string,total_bookings:int,trends:string)

# External events (injected by EventSimulator, not agent actions)
user_approve_booking(user:string,booking_type:string,booking_id:string)

